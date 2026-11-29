using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// descend x= y= z= [near=]: down to a place under the ground — a cave, a seam of coal, clay deep down — by a staircase
    /// it digs itself, as a player digs his way down to what he found (19.10 e373/e368, the player to Клод: «ты волен строить
    /// ступеньки самостоятельно… просто выкопай себе их до нужного места»). The walk's steps (Steps.cs) go only over the land
    /// under the open sky («no way there even with steps» to a cave 20 under him), and a dig straight down shut him in a
    /// pit the walk then filled to climb out of: «out of a hole … 4 block(s) put under my feet» — his own way down.
    ///
    /// Each step is one forward and one down: the four cells there dug (two over the head, the body's two), then the step
    /// down into them; level (two cells) once at the place's height. Toward the place while it is farther off than deep,
    /// then round its own column, a ring of eight (3×3 round a pillar, as the mine's winding stair), a step lower at each. Never through a step of its own (a floor it stood on: the
    /// staircase stays walkable), water, lava, a road, what someone built, a claim, the middle of a village; rock wants a
    /// pickaxe. Broken into a hollow with a way on from there: the walk takes it. The staircase stays, a way up and down
    /// for everyone (each step one up, room over the head).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int DescendMaxSteps = 200, DescendMaxDist = 64, DescendBuiltR = 1, DescendDropMax = 12, DescendKeepStones = 16;

        class StairStep
        {
            public BlockFacing Facing;
            public BlockPos Land;                                   // the cell the feet are in after it
            public int Jump;                                        // a jump down at its end: how far (none when 0)
            public bool Fill;                                       // a block from the bag put under Land first (a hollow under it)
            public readonly List<BlockPos> Cells = new List<BlockPos>();      // to dig, top first
            public double Score;
        }

        IEnumerable<object> DescendSkill(JObject o)
        {
            // «descend 512112 94 511905»: bare words come as text (ctl.py), the three numbers are the place.
            if (o["pos"] == null && o["x"] == null && o["text"] != null)
            {
                var nums = new List<double>();
                foreach (string w in ((string)o["text"]).Replace(",", " ").Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    double v;
                    if (double.TryParse(w, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out v)) nums.Add(v);
                }
                if (nums.Count >= 3)
                {
                    o["x"] = nums[0];
                    o["y"] = nums[1];
                    o["z"] = nums[2];
                }
            }
            if (o["pos"] == null && (o["x"] == null || o["z"] == null)) throw new TaskFail("descend x= y= z= (or pos=[x,y,z]): the place under the ground to dig down to");
            if (o["pos"] == null && o["y"] == null) throw new TaskFail("descend wants y= too: how deep the place is (find tells it)");
            if (bot.MountedOn != null) throw new TaskFail("I sit on something: get off first");
            Vec3d target = TargetOf(o);
            var goal = new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z), 0);
            double far = HorizDist(bot.ServerPos.XYZ, Center(goal));
            if (far > DescendMaxDist)
                throw new TaskFail("the place " + P(goal) + " is " + (int)far + " m off: walk over the land to it first (goto x z), then descend", "no_path");
            for (int i = 0; i < 40 && LoadArea(Math.Min(goal.X, bot.ServerPos.AsBlockPos.X) - 8, Math.Min(goal.Z, bot.ServerPos.AsBlockPos.Z) - 8,
                Math.Max(goal.X, bot.ServerPos.AsBlockPos.X) + 8, Math.Max(goal.Z, bot.ServerPos.AsBlockPos.Z) + 8) > 0; i++) yield return 0.25;
            // A thing in the rock (a seam, clay): beside it at its height, where its side is in sight. A place in the air of a
            // cave: the floor under it.
            bool solid = !Free(goal);
            // Where one stands at it: the place itself, or a cell beside it (by a translocator, a chest, in a cave).
            BlockPos standAt = Standable(goal) ? goal : StandNear(goal.X, goal.Y, goal.Z, 3, false);
            if (!solid && !Standable(goal) && standAt != null) goal = standAt;
            double near = Math.Max(1.0, Math.Min(4.0, (double?)o["near"] ?? (solid ? 1.6 : 1.2)));
            Vec3d mid = Center(goal);
            BlockPos start = StepStart() ?? BodyFeet();
            if (start.Y - goal.Y < 2)
            {
                // Not under me: an ordinary walk.
                foreach (object s in GotoSkill(new Vec3d(goal.X + 0.5, goal.Y, goal.Z + 0.5), near)) yield return s;
                job.Status = "the place is not under me (" + P(goal) + "): walked; " + job.Status;
                yield break;
            }
            // A way on foot there already (a staircase, a cave mouth, a station's corridor): walked, as a player takes the way
            // there is.
            if (standAt != null && PathExists(bot.ServerPos.XYZ, Center(standAt), 1))
            {
                var walked = new bool[1];
                foreach (object s in TryWalk(Center(standAt), Math.Min(near, 1.2), walked)) yield return s;
                if (walked[0])
                {
                    job.Status = "down at " + P(bot.ServerPos.XYZ) + " by a way on foot there already (nothing dug)";
                    yield break;
                }
            }
            var floors = new HashSet<long>();                  // the cells stood on: the staircase's own steps, never dug
            var cutOk = new Dictionary<long, bool>();
            var badCells = new HashSet<long>();                // dug in vain
            var dug = new Dictionary<string, int>();
            BlockPos top = start.Copy();
            BlockFacing last = null;
            int steps = 0, blocks = 0, walks = 0;
            var jumps = new List<string>();
            int[] filled = new int[1], shed = new int[1];
            string why = null, reason = "blocked";
            bool there = false, sentOn = false, mayFill = true;
            for (int guard = 0; guard < DescendMaxSteps * 2 && steps < DescendMaxSteps; guard++)
            {
                if (bot == null || !bot.Alive) throw new TaskFail("died on the way down");
                BlockPos feet = StepStart() ?? BodyFeet();
                floors.Add(Key(feet.DownCopy()));
                int dy = feet.Y - goal.Y;
                double h = HorizDist(Center(feet), mid);
                if (Math.Abs(dy) <= 1 && h <= near && (dy == 0 || !solid || CanHit(goal)))
                {
                    there = true;
                    break;
                }
                if (dy < -1)
                {
                    why = "I am lower than the place now (at " + P(feet) + ")";
                    break;
                }
                HoldTorch();
                bool down = dy > 0;
                bool close = h <= near + 1.0;
                // Still deep by it: round the place's own column, a ring of eight cells (3×3 round a pillar), a step lower at
                // each — as the mine's winding stair (Minestair.cs). 2×2 was too tight: the floors four apart left three
                // cells over a step, and the walk back up stuck (21.10 on the stand).
                int at = RingIndex(feet.X - goal.X, feet.Z - goal.Z);
                var refused = new List<string>();
                StairStep best = null;
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    StairStep st = StairStepFor(feet, f, down, goal.Y, floors, cutOk, badCells, refused, mayFill);
                    if (st == null) continue;
                    double hNew = HorizDist(Center(st.Land), mid);
                    int to = RingIndex(st.Land.X - goal.X, st.Land.Z - goal.Z);
                    if (down && close && st.Land.Y > goal.Y)
                        st.Score = (at >= 0 && to == (at + 1) % 8 ? 0 : to >= 0 ? 3 : 6) + 0.1 * hNew;
                    else st.Score = hNew + (f == last ? 0 : 0.25);
                    // Over a hollow only when no step on firm ground goes down: a block of the bag spent, a jump the last.
                    if (st.Fill) st.Score += 100;
                    else if (st.Jump > 0 && st.Land.Y > goal.Y + 1) st.Score += 200;
                    if (best == null || st.Score < best.Score) best = st;
                }
                if (best == null)
                {
                    // Nothing more to dig: a way on foot from here to where one stands at it, if there is one (the stair
                    // came out by a cellar, a station's corridor).
                    if (standAt != null && walks < 3)
                    {
                        walks++;
                        if (PathExists(bot.ServerPos.XYZ, Center(standAt), 1))
                        {
                            var walked = new bool[1];
                            foreach (object s in TryWalk(Center(standAt), Math.Min(near, 1.2), walked)) yield return s;
                            if (walked[0])
                            {
                                there = true;
                                break;
                            }
                        }
                    }
                    why = "no way on down from " + P(feet) + ": " + string.Join("; ", refused.ToArray());
                    if (why.Contains("water") || why.Contains("lava")) reason = "hazard";
                    else if (why.Contains("too weak") || why.Contains("pickaxe")) reason = "no_item";
                    // The place inside something built (a translocator's station, a cellar): no digging into it — its way in.
                    else if (why.Contains("something built") && feet.Y - goal.Y <= 8 && h <= 8)
                        why += "; the place lies inside something built: in by its own way (a corridor, a door, a recorded route), not dug";
                    break;
                }
                var fail = new string[1];
                foreach (object s in DigStairStep(best, dug, fail)) yield return s;
                if (fail[0] != null)
                {
                    foreach (BlockPos q in best.Cells) if (!Free(q)) badCells.Add(Key(q));
                    if (fail[0].Contains("too weak"))
                    {
                        why = fail[0];
                        reason = "no_item";
                        break;
                    }
                    Progress("the step " + best.Facing.Code + " of " + P(feet) + " did not go: " + Clip(fail[0], 140));
                    continue;
                }
                if (best.Fill)
                {
                    // As a player bridges down a gap: the game sets no block against air (22.10 on the stand: «nothing to
                    // set … against yet» under a step a cell off the floor) — so first a block where the step lands, on
                    // the side of the floor he stands on, one under it, and the first taken back: the step on the second.
                    var floorWhy = new string[1];
                    IBlockAccessor ba = sapi.World.BlockAccessor;
                    BlockPos prop = best.Land.DownCopy();
                    bool leans = false;
                    foreach (BlockFacing nf in BlockFacing.ALLFACES) if (!Free(prop.AddCopy(nf))) leans = true;
                    if (!leans) foreach (object s in PutFiller(best.Land, floorWhy)) yield return s;
                    if (floorWhy[0] == null) foreach (object s in PutFiller(prop, floorWhy)) yield return s;
                    if (floorWhy[0] == null) filled[0]++;
                    if (!leans && !Free(best.Land))
                    {
                        var outcome = new string[2];
                        foreach (object s in DigBlock(best.Land, outcome, null, false, BreakWhy.Way)) yield return s;
                        if (!Free(best.Land) && floorWhy[0] == null)
                            floorWhy[0] = "could not take back the block at " + P(best.Land) + ": " + (outcome[1] ?? outcome[0] ?? "it stays");
                    }
                    if (floorWhy[0] != null)
                    {
                        mayFill = false;
                        Progress("over the hollow at " + P(best.Land) + ": " + Clip(floorWhy[0], 140));
                        continue;
                    }
                }
                foreach (object s in CenterOn(Center(best.Land))) yield return s;
                yield return 0.3;
                for (double until = Seconds + 4; Seconds < until && !bot.OnGround;) yield return null;
                BlockPos now = BodyFeet();
                // Landed on a translocator (it was the place): it sent the body on, as it does a player.
                if (HorizDist(Center(now), Center(feet)) > 16)
                {
                    sentOn = true;
                    there = true;
                    break;
                }
                if (best.Jump > 0)
                {
                    jumps.Add("a jump down " + best.Jump + " into the hollow at " + P(feet.AddCopy(best.Facing)));
                    Progress("jumped down " + best.Jump + " into a hollow under the stair, onto " + P(best.Land) + " (" + (int)Health() + " health left)");
                }
                if (now.X != best.Land.X || now.Z != best.Land.Z || now.Y > best.Land.Y || now.Y < best.Land.Y - 3)
                {
                    why = "could not step down onto " + P(best.Land) + " (at " + P(bot.ServerPos.XYZ) + ")";
                    break;
                }
                foreach (BlockPos q in best.Cells) blocks++;
                steps++;
                last = best.Facing;
                if (steps % 5 == 0)
                {
                    Progress("a staircase down: " + steps + " steps, at " + P(now) + ", " + (now.Y - goal.Y) + " to go down");
                    foreach (object s in ShedStones(shed, false)) yield return s;
                }
                // Broken into a hollow: the walk from here, when it has a way there (a cave's floor, a corridor), at most twice.
                if (walks < 2 && standAt != null && Opened(now, best))
                {
                    walks++;
                    if (PathExists(bot.ServerPos.XYZ, Center(standAt), 1))
                    {
                        var walked = new bool[1];
                        foreach (object s in TryWalk(Center(standAt), Math.Min(near, 1.2), walked)) yield return s;
                        if (walked[0])
                        {
                            there = true;
                            break;
                        }
                    }
                }
            }
            if (there && !solid && !sentOn && HorizDist(bot.ServerPos.XYZ, mid) > 0.6)
            {
                var walked = new bool[1];
                foreach (object s in TryWalk(mid, 0.6, walked)) yield return s;
            }
            if (!sentOn) foreach (object s in ShedStones(shed, true)) yield return s;
            string what = DugWords(dug);
            string stair = steps == 0 ? "nothing dug" : "a staircase of " + steps + " steps I dug from " + P(top) + " (" + what + "); it stays, the way back up for anyone (goto " + P(top) + ")"
                + (filled[0] > 0 ? "; " + filled[0] + " block(s) of my bag put under its steps over a hollow" : "")
                + (jumps.Count > 0 ? "; on it " + string.Join(", ", jumps.ToArray()) + ": from below no way up by it there — out by the place's own way, or blocks put under my feet" : "")
                + (shed[0] > 0 ? "; " + shed[0] + " loose stones dropped on the way (" + DescendKeepStones + " kept)" : "")
                + (sentOn ? "; the translocator there sent me on to " + P(bot.ServerPos.XYZ) : "");
            if (!there)
            {
                if (why == null) why = "stopped after " + steps + " steps";
                throw new TaskFail("down to " + P(bot.ServerPos.XYZ) + ", not to " + P(goal) + ": " + why + "; " + stair, reason);
            }
            job.Status = "down at " + P(bot.ServerPos.XYZ) + " by the place " + P(goal) + ": " + stair + "; " + CarriedText();
        }

        /// <summary>
        /// The step from feet facing f (down: one forward and one down, level: one forward), or null with the reason added to
        /// refused: its cells dug only where it may (CutOk, with clay; not a step of its own, nor a cell dug in vain), firm
        /// ground under where it lands (or a drop of two at most, not below the place), no water or lava in it.
        /// </summary>
        StairStep StairStepFor(BlockPos feet, BlockFacing f, bool down, int floorY, HashSet<long> floors, Dictionary<long, bool> cutOk,
            HashSet<long> badCells, List<string> refused, bool mayFill)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos b = feet.AddCopy(f);
            var st = new StairStep { Facing = f, Land = down ? b.DownCopy() : b.Copy() };
            // Down: four high over the step (the body 1.85 and the jump up it again: three were too few, 21.10 on the stand
            // the walk back up a stair three high stuck at every step); the head's cell first, the one over it seen past it.
            st.Cells.Add(b.UpCopy());
            if (down) st.Cells.Add(b.UpCopy(2));
            st.Cells.Add(b.Copy());
            if (down) st.Cells.Add(b.DownCopy());
            foreach (BlockPos q in st.Cells)
            {
                long k = Key(q);
                if (floors.Contains(k))
                {
                    refused.Add(f.Code + ": my own step");
                    return null;
                }
                if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0)
                {
                    refused.Add(f.Code + ": " + FluidWord(q) + " at " + P(q));
                    return null;
                }
                if (Free(q)) continue;
                if (badCells.Contains(k))
                {
                    refused.Add(f.Code + ": " + BlockName(q) + " at " + P(q) + " would not dig");
                    return null;
                }
                bool ok;
                if (!cutOk.TryGetValue(k, out ok)) cutOk[k] = ok = StairClearOk(q) && !SettlementCore(q);
                if (!ok)
                {
                    refused.Add(f.Code + ": " + BlockName(q) + " at " + P(q) + CutWhy(q));
                    return null;
                }
            }
            // Firm under where it lands; a hollow under it: a drop of two at most onto firm ground, not lower than the place —
            // or, the last step, a jump down into it at the place's height that leaves the body well (at least 3 health over
            // the game's fall damage, about the height less 3.5), as a player drops into a cave or a station's hall he broke
            // into from above (21.10 e432 on the stand: the stair came out over Ледовая's hall 5 above the translocator).
            // A cave on the way (22.10 e439: Клод to Ледовая at 91 on a ceiling a block thick, the cave's floor 8 under it on
            // every side but his own step): a block of the bag under the step, the stair on down through the hollow and still
            // a way back up; with none, a jump onto its floor that leaves the body at least half its health, and the stair on
            // from there.
            BlockPos land = st.Land;
            int depth = -1;                                         // how far under the step the hollow's floor is
            for (int k = 0; k <= DescendDropMax; k++)
            {
                if (ba.GetBlock(land, BlockLayersAccess.Fluid).Id != 0) break;
                if (!Free(land.DownCopy()))
                {
                    depth = k;
                    break;
                }
                if (land.Y - 1 < floorY) break;
                land = land.DownCopy();
            }
            if (depth >= 0 && depth <= 2)
            {
                st.Land = land;
                return st;
            }
            double hurt = feet.Y - land.Y - 3.5;
            if (depth > 2 && land.Y <= floorY + 1 && hurt <= Health() - 3)
            {
                st.Land = land;
                st.Jump = feet.Y - land.Y;
                return st;
            }
            BlockPos prop = st.Land.DownCopy();
            if (mayFill && Free(prop) && ba.GetBlock(prop, BlockLayersAccess.Fluid).Id == 0 && CountCarried(MineFiller) > 0)
            {
                st.Fill = true;
                return st;
            }
            if (depth > 2 && hurt <= Health() / 2)
            {
                st.Land = land;
                st.Jump = feet.Y - land.Y;
                return st;
            }
            refused.Add(f.Code + ": a hollow under " + P(st.Land) + (depth > 2 ? ", its floor " + (feet.Y - land.Y) + " down: too far to jump with "
                + (int)Health() + " health" : ", no floor in sight") + (mayFill ? ", and no block of soil or cobblestone in my bag to step on" : ""));
            return null;
        }

        /// <summary>
        /// A block of soil or cobblestone (MineFiller) set at q from the hand or the bag — the hand too: the game puts the
        /// block in the hand to set it, and the rest stays there (22.10 on the stand: the second block «none in my bag» with
        /// 15 soil in the hand). why[0]: why not.
        /// </summary>
        IEnumerable<object> PutFiller(BlockPos q, string[] why)
        {
            string code = null;
            var slots = new List<ItemSlot> { bot.RightHandItemSlot };
            for (int i = 0; bag != null && i < bag.Count; i++) slots.Add(bag[i]);
            foreach (ItemSlot s in slots)
                if (code == null && s != null && !s.Empty && MineFiller(s.Itemstack)) code = s.Itemstack.Collectible.Code.Path;
            if (code == null)
            {
                why[0] = "no block of soil or cobblestone left in my bag to set at " + P(q);
                yield break;
            }
            string err = null;
            IEnumerator<object> put = PlaceSkill(new JObject { ["what"] = code, ["cells"] = new JArray((object)new JArray(q.X, q.Y, q.Z)) }).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!put.MoveNext()) break;
                }
                catch (TaskFail e)
                {
                    err = e.Message;
                    break;
                }
                yield return put.Current;
            }
            if (Free(q)) why[0] = "could not set a block of " + code + " at " + P(q) + (err != null ? ": " + Clip(err, 120) : "");
        }

        /// <summary>
        /// Loose stones the digging dropped and the bag took as a player's does: a stock kept (8 with a clay make 2
        /// cobblestone), the rest left on the stair, as a player throws out what fills his bag (22.10 e439: Клод came down
        /// to 91 with 233 stone-peridotite). On the way only a handful at a time (16 over the stock); at the end all over it.
        /// shed[0]: how many dropped.
        /// </summary>
        IEnumerable<object> ShedStones(int[] shed, bool end)
        {
            System.Func<ItemStack, bool> stone = st => st.Item != null && st.Collectible.Code.Path.StartsWith("stone-");
            int extra = CountCarried(stone) - DescendKeepStones;
            if (extra <= 0 || (!end && extra < DescendKeepStones)) yield break;
            while (extra > 0)
            {
                ItemStack st = TakeOut(stone, extra);
                if (st == null) break;
                extra -= st.StackSize;
                shed[0] += st.StackSize;
                PutDown(st, bot.ServerPos.XYZ, 3600);
                yield return 0.2;
            }
        }

        /// <summary>
        /// A cell of the staircase it may clear: ground it may cut (CutOk, clay too), or something small on the ground — a
        /// layer of snow, a loose stone, a plant — taken off by hand (the place of 19.10 lay under snowlayer-3).
        /// </summary>
        bool StairClearOk(BlockPos q)
        {
            // Not right by what is built (a block round about), not two as the walk's steps: a staircase through the rock
            // passes a buried ruin a block off (21.10 e432 on the stand, the way to Ледовая: a dry stone fence at 82 shut
            // every side of the stair within 2, and it stood 46 over the translocator).
            if (CutOk(q, true, DescendBuiltR)) return true;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
            string c = b?.Code?.Path ?? "";
            bool small = c.StartsWith("snowlayer") || c.StartsWith("loose") || c.StartsWith("tallgrass") || c.StartsWith("flower")
                || c.StartsWith("fern") || c.StartsWith("mushroom") || (b != null && b.Replaceable >= 5000);
            if (!small || ba.GetBlockEntity(q) != null || RoadAt(q) || WorkBlocked(q, null) != null) return false;
            foreach (BlockFacing f in BlockFacing.ALLFACES) if (ba.GetBlock(q.AddCopy(f), BlockLayersAccess.Fluid).Id != 0) return false;
            return true;
        }

        string FluidWord(BlockPos q)
        {
            string c = sapi.World.BlockAccessor.GetBlock(q, BlockLayersAccess.Fluid)?.Code?.Path ?? "";
            return c.StartsWith("lava") ? "lava" : "water";
        }

        /// <summary>Why CutOk said no, in words for the agent.</summary>
        string CutWhy(BlockPos q)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
            foreach (BlockFacing f in BlockFacing.ALLFACES)
                if (ba.GetBlock(q.AddCopy(f), BlockLayersAccess.Fluid).Id != 0) return " (" + FluidWord(q.AddCopy(f)) + " by it)";
            if (b.RequiredMiningTier > CarriedTier(ToolFor(b)))
                return " (too hard for what I carry: needs a " + (ToolFor(b)?.ToString().ToLowerInvariant() ?? "tool") + " of tier " + b.RequiredMiningTier + ")";
            if (RoadAt(q)) return " (a road)";
            if (SettlementCore(q)) return " (the middle of a village)";
            if (ba.GetBlockEntity(q) != null || BuiltNear(q, DescendBuiltR)) return " (something built right by it: walk out to open ground first)";
            if (WorkBlocked(q, null) != null) return " (" + WorkBlocked(q, null) + ")";
            return " (not natural ground)";
        }

        /// <summary>The step's cells dug, top first; a block that falls into one (gravel, sand) dug again.</summary>
        IEnumerable<object> DigStairStep(StairStep st, Dictionary<string, int> dug, string[] fail)
        {
            for (int round = 0; round < 3; round++)
            {
                bool again = false;
                foreach (BlockPos q in st.Cells)
                {
                    for (int t = 0; t < 12 && !Free(q); t++)
                    {
                        if (!StairClearOk(q))
                        {
                            fail[0] = BlockName(q) + " at " + P(q) + CutWhy(q);
                            yield break;
                        }
                        if (!CanHit(q))
                        {
                            fail[0] = "the " + BlockName(q) + " at " + P(q) + " is not in reach or sight from where I stand";
                            yield break;
                        }
                        string name = BlockName(q);
                        var outcome = new string[2];
                        // The tool of the tier the block wants into the hand: the dig takes the first pickaxe in the bag
                        // (21.10 22:52 live: Нарам's copper one for olivine at 78, his iron one in the bag — «too weak»).
                        EquipFor(sapi.World.BlockAccessor.GetBlock(q, BlockLayersAccess.Solid));
                        foreach (object s in DigBlock(q, outcome, null, false, BreakWhy.Way)) yield return s;
                        if (!Free(q) && BlockName(q) == name)
                        {
                            fail[0] = "could not dig the " + name + " at " + P(q) + ": " + (outcome[1] ?? outcome[0] ?? "it stays");
                            yield break;
                        }
                        int n;
                        dug.TryGetValue(Family(name), out n);
                        dug[Family(name)] = n + 1;
                        yield return 0.2;                   // what lies over it falls in, if it falls
                        if (!Free(q)) again = true;
                    }
                    if (!Free(q))
                    {
                        fail[0] = "the " + BlockName(q) + " at " + P(q) + " keeps falling in";
                        yield break;
                    }
                }
                if (!again) yield break;
                bool all = true;
                foreach (BlockPos q in st.Cells) if (!Free(q)) all = false;
                if (all) yield break;
            }
        }

        /// <summary>The step landed in open space beyond what it dug: a cell beside it, at the feet and the head, open.</summary>
        bool Opened(BlockPos feet, StairStep st)
        {
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                BlockPos n = feet.AddCopy(f);
                if (f == st.Facing.Opposite) continue;          // the way it came
                if (Free(n) && Free(n.UpCopy())) return true;
            }
            return false;
        }

        /// <summary>A walk that fails says so in walked[0] = false instead of failing the job.</summary>
        IEnumerable<object> TryWalk(Vec3d to, double near, bool[] walked)
        {
            IEnumerator<object> walk = WalkTo(to, near).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!walk.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    Progress("the walk on from " + P(bot.ServerPos.XYZ) + " did not go: " + Clip(f.Message, 140));
                    yield break;
                }
                yield return walk.Current;
            }
            walked[0] = HorizDist(bot.ServerPos.XYZ, to) <= near + 0.5 && Math.Abs(bot.ServerPos.Y - to.Y) <= 1.5;
        }

        static string DugWords(Dictionary<string, int> dug)
        {
            if (dug.Count == 0) return "nothing dug";
            var parts = new List<string>();
            int total = 0;
            foreach (KeyValuePair<string, int> kv in dug)
            {
                parts.Add(kv.Key + " " + kv.Value);
                total += kv.Value;
            }
            return total + " block(s) dug: " + string.Join(", ", parts.ToArray());
        }

        // The ring round a column, clockwise seen from above (+X east, +Z south): each next one a step off the one before.
        static readonly int[][] Ring = { new[] { -1, -1 }, new[] { 0, -1 }, new[] { 1, -1 }, new[] { 1, 0 }, new[] { 1, 1 }, new[] { 0, 1 },
            new[] { -1, 1 }, new[] { -1, 0 } };

        /// <summary>Which cell of the ring round a column an offset from it is; -1 when not on it.</summary>
        static int RingIndex(int dx, int dz)
        {
            for (int i = 0; i < Ring.Length; i++) if (Ring[i][0] == dx && Ring[i][1] == dz) return i;
            return -1;
        }

        /// <summary>The order to type for a place, as the hints give it: «descend x=… y=… z=…».</summary>
        static string DescendOrder(Vec3d p) => "descend x=" + (int)Math.Floor(p.X) + " y=" + (int)Math.Floor(p.Y + 0.01) + " z=" + (int)Math.Floor(p.Z);
    }
}
