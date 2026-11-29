using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Steps from the bag where no walk goes (18.10: «нужно учить ботов возводить себе временные или постоянные
    /// постройки, ступеньки из земли или любых других блоков, с помощью которых смогут забираться на скалы … каждый НПС должен
    /// уметь делать что-то подобное»). Смоляной Бор lies in a hollow among gravel slopes with drops of 3–6 blocks: «no path» to
    /// the pines, the clay and the bushes up there, again and again (e220).
    ///
    /// When a walk finds no way, or is stuck on it, a search of its own (a walker's moves — a step up of one, a drop of up to
    /// three — and three moves a player makes with blocks) finds the cheapest way with as few blocks as it takes:
    ///  - up a ledge 2–6 high: a staircase one walks up and down again, kept for everyone (StairUp; since 20.10:
    ///    «не делают ступеньки по которым можно будет забраться и спуститься»), the blocks it wants dug round about; where
    ///    the ground takes no staircase (or steps=temp) a pillar under the feet, a hop and a block from the bag at a time
    ///    (Pits.cs PillarUp), as a player pillars up beside a cliff, then the step onto the ledge;
    ///  - down a drop of 4–16: a column hung on the cliff's side from the edge, stood on, and dug out from under the feet a
    ///    block at a time while the next ones are put under it (three blocks do for any height; all come back to the bag);
    ///  - down one's own pillar (or any temporary steps left by a bot): the block under the feet dug out, the bot drops a block.
    /// What it takes is counted first: missing blocks are dug by hand from soft natural ground near by, else the walk fails
    /// saying which and how many. Steps go only on natural ground under the open sky: not in a house, not on a road, not in a
    /// claim, never against what someone built. What is put stays in claudebots/steps.json (temporary or kept); `steps clean`
    /// takes a bot's temporary steps back into its bag (a staircase stays), `steps keep` leaves them as a way for everyone;
    /// `steps=temp` only temporary ones (a pillar); `steps=off` builds nothing.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        // (a pillar up to 16: out of a pit of rock no step can be cut into without a pickaxe — 20.10 lab ab, Любава's hollow)
        const int StepMaxUp = 16, StepMaxDown = 16, StepPlanNodes = 9000;

        // ---- what goes under the feet ----

        /// <summary>Blocks a bot spends on steps, the cheapest first (the player: «из земли или любых других блоков»).</summary>
        static readonly string[] StepKinds = { "soil-", "forestfloor", "packeddirt", "gravel-", "sand-", "muddygravel", "cobblestone-", "rock-",
            "peat-", "stonepath-", "log-placed-", "debarkedlog-", "log-grown-" };

        /// <summary>
        /// A block stood on as on a whole one: its footprint full, as high as a whole block or a little lower — the stone path
        /// (cube-lowered, 15/16, as a road; a step up from it is still one block). e427, Клод 21.10: 62 of them in the bag and
        /// «no blocks to stand on». A slab is not one.
        /// </summary>
        static bool StandCube(Block b)
        {
            if (FullCube(b)) return true;
            if (b == null || b.Id == 0 || b.CollisionBoxes == null || b.CollisionBoxes.Length != 1) return false;
            Cuboidf c = b.CollisionBoxes[0];
            return c.X1 <= 0 && c.Y1 <= 0 && c.Z1 <= 0 && c.X2 >= 1 && c.Z2 >= 1 && c.Y2 >= 0.9f;
        }

        /// <summary>A whole solid block with nothing in it (no chest, no ore, no glass): a step one stands on.</summary>
        static bool StepBlockKind(Block b, bool hanging)
        {
            if (b == null || b.Id == 0 || b.Code == null || b.EntityClass != null || b is BlockMicroBlock || !StandCube(b)) return false;
            string p = b.Code.Path;
            bool known = false;
            foreach (string k in StepKinds) if (p.StartsWith(k)) known = true;
            if (!known) return false;
            // Gravel and sand slide off anything but a block straight under them: a pillar, not a hanging column. A lowered
            // block neither: the column down counts the feet by whole blocks (ColumnDown).
            return !hanging || (!Falls(b) && FullCube(b));
        }

        static bool Falls(Block b)
        {
            if (b?.BlockBehaviors == null) return false;
            foreach (BlockBehavior bh in b.BlockBehaviors) if (bh != null && bh.GetType().Name.Contains("Falling")) return true;
            return false;
        }

        bool IsStepItem(ItemStack st, bool hanging) => st?.Block != null && StepBlockKind(st.Block, hanging) && (cargo == null || !cargo(st));

        /// <summary>What the job carries for someone (a give on its way): no steps of it (18.10 e257 Чеслава: «несу шесть
        /// брёвен сосны» — two pillars of steps from her bag took the logs on the way, and the give found none).</summary>
        System.Func<ItemStack, bool> cargo;

        /// <summary>The slot to take the next step from: the cheapest kind carried (the hands too).</summary>
        ItemSlot StepSlot(bool hanging)
        {
            var slots = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            foreach (string k in StepKinds)
            {
                foreach (ItemSlot s in slots)
                {
                    if (s == null || s.Empty || !IsStepItem(s.Itemstack, hanging)) continue;
                    if (s.Itemstack.Collectible.Code.Path.StartsWith(k)) return s;
                }
            }
            return null;
        }

        int StepBlocksCarried(bool hanging) => CountCarried(st => IsStepItem(st, hanging));

        /// <summary>
        /// Loose stones carried, said for what they are when steps are short (e427: Клод dug 13 of peridotite «for steps» and
        /// had «no blocks to stand on» — stones are things, not blocks; eight with a clay make two cobblestone).
        /// </summary>
        string LooseStonesNote()
        {
            string code = null;
            int n = CountCarried(st =>
            {
                bool stone = st.Item != null && st.Collectible.Code.Path.StartsWith("stone-");
                if (stone && code == null) code = st.Collectible.Code.Path;
                return stone;
            });
            return n == 0 ? "" : "; " + code + (n > 1 ? " x" + n : "") + " in my bag " + (n > 1 ? "are loose stones" : "is a loose stone")
                + " — things, not blocks: 8 of them with a clay make 2 cobblestone (craft)";
        }

        // ---- where steps may go ----

        /// <summary>Ground nature made (or a road on it): what steps may lean on and lead to — not a wall, a roof, a fence.</summary>
        bool NaturalGround(BlockPos p)
        {
            Block b = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
            if (HoleWall(b)) return true;
            string c = b?.Code?.Path ?? "";
            // Not cobblestone or planks: walls and floors are built of them (a step of cobblestone a bot put counts: StepAt).
            if (c.StartsWith("forestfloor") || c.StartsWith("rawclay-") || c.StartsWith("peat-") || c.StartsWith("snowblock") || c.StartsWith("glacierice")) return true;
            return StepAt(p) != null;
        }

        // A step of stone path a bot put is its step, not a road (e427): built on, cut away, taken back like any step.
        bool RoadAt(BlockPos p) => RoadPaved(sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid)) && StepAt(p) == null;

        /// <summary>A cell steps may be put in: open to the sky (no roof, no cellar), nobody's claim, empty or with grass in it.</summary>
        bool StepCellOk(BlockPos p)
        {
            Block b = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
            if (b.Id != 0 && b.Replaceable < 6000) return false;
            if (sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) return false;
            return WorkBlocked(p, null) == null;
        }

        bool DeepAt(BlockPos p) => sapi.World.BlockAccessor.GetBlock(p.UpCopy(), BlockLayersAccess.Fluid).Id != 0;

        // ---- the steps put: claudebots/steps.json, for all bots ----

        class StepBlock
        {
            public int X, Y, Z, Bot;
            public string Code;
            public double T;
            public bool Keep;
        }

        static List<StepBlock> stepBlocks;
        static List<double[]> stepCrossings;        // [x, y, z, unix time] of each step built where no walk went
        static string StepsPath => Path.Combine(GamePaths.DataPath, "claudebots", "steps.json");

        void StepsLoad()
        {
            if (stepBlocks != null) return;
            stepBlocks = new List<StepBlock>();
            stepCrossings = new List<double[]>();
            try
            {
                if (!File.Exists(StepsPath)) return;
                JObject m = JObject.Parse(File.ReadAllText(StepsPath));
                if (m["blocks"] is JArray arr)
                {
                    foreach (JToken t in arr)
                    {
                        if (!(t is JObject o)) continue;
                        stepBlocks.Add(new StepBlock { X = (int)o["x"], Y = (int)o["y"], Z = (int)o["z"], Code = (string)o["code"], Bot = (int?)o["bot"] ?? 0,
                            T = (double?)o["t"] ?? 0, Keep = (bool?)o["keep"] ?? false });
                    }
                }
                if (m["crossings"] is JArray cr)
                {
                    foreach (JToken t in cr)
                        if (t is JArray a && a.Count >= 4) stepCrossings.Add(new[] { (double)a[0], (double)a[1], (double)a[2], (double)a[3] });
                }
            }
            catch (Exception e)
            {
                Log("cannot read steps.json: " + e.Message);
            }
        }

        void StepsSave()
        {
            try
            {
                var arr = new JArray();
                foreach (StepBlock s in stepBlocks)
                    arr.Add(new JObject { ["x"] = s.X, ["y"] = s.Y, ["z"] = s.Z, ["code"] = s.Code, ["bot"] = s.Bot, ["t"] = Math.Round(s.T), ["keep"] = s.Keep });
                var cr = new JArray();
                foreach (double[] c in stepCrossings) cr.Add(new JArray(c[0], c[1], c[2], Math.Round(c[3])));
                var m = new JObject { ["ts"] = Math.Round(Now(), 2), ["blocks"] = arr, ["crossings"] = cr };
                string tmp = StepsPath + ".tmp";
                File.WriteAllText(tmp, m.ToString(Formatting.Indented));
                File.Move(tmp, StepsPath, true);
            }
            catch (Exception e)
            {
                Log("cannot write steps.json: " + e.Message);
            }
        }

        static string Family(string code)
        {
            if (code == null) return "";
            int i = code.IndexOf('-');
            return i < 0 ? code : code.Substring(0, i);
        }

        /// <summary>The step a bot put at p, while the block there is still of its kind (grass grows on soil); else null.</summary>
        StepBlock StepAt(BlockPos p)
        {
            StepsLoad();
            for (int i = stepBlocks.Count - 1; i >= 0; i--)
            {
                StepBlock s = stepBlocks[i];
                if (s.X != p.X || s.Y != p.Y || s.Z != p.Z) continue;
                Block b = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
                if (b?.Code != null && Family(b.Code.Path) == Family(s.Code)) return s;
                stepBlocks.RemoveAt(i);         // dug or changed by someone: no longer a step
                StepsSave();
                return null;
            }
            return null;
        }

        void StepPut(BlockPos p, Block b, bool keep)
        {
            StepsLoad();
            stepBlocks.RemoveAll(s => s.X == p.X && s.Y == p.Y && s.Z == p.Z);
            stepBlocks.Add(new StepBlock { X = p.X, Y = p.Y, Z = p.Z, Code = b.Code.Path, Bot = def?.Id ?? 0, T = Now(), Keep = keep });
            StepsSave();
        }

        void StepTaken(BlockPos p)
        {
            StepsLoad();
            if (stepBlocks.RemoveAll(s => s.X == p.X && s.Y == p.Y && s.Z == p.Z) > 0) StepsSave();
        }

        void StepCrossed(BlockPos at)
        {
            StepsLoad();
            stepCrossings.Add(new double[] { at.X, at.Y, at.Z, Now() });
            stepCrossings.RemoveAll(c => Now() - c[3] > 14 * 86400);
            if (stepCrossings.Count > 400) stepCrossings.RemoveAt(0);
            StepsSave();
        }

        /// <summary>The order's word on steps: "off" (none), "keep" (a staircase that stays), "temp" (never a staircase), or null (temporary; a staircase where it is wanted).</summary>
        string StepsWord()
        {
            // A chain's "steps" is its list of orders (seq), not this word (18.10: «Can not convert Array to String» in seq).
            JToken t = job?.Args?["steps"];
            if (t == null) return null;
            if (t.Type == JTokenType.Boolean) return (bool)t ? null : "off";
            if (t.Type != JTokenType.String) return null;
            return ((string)t).Trim().ToLowerInvariant();
        }

        // ---- the search ----

        const int MoveWalk = 1, MovePillar = 2, MoveColumn = 3, MoveDigOwn = 4, MoveCutDown = 5, MoveCutUp = 6, MoveDrop = 7, MoveDoor = 8;

        // What a search may use: the bag's blocks (PlanBlocks); none at all — walks and temporary steps taken back
        // (PlanBare); none, and the ground under the feet at a drop's edge cut away too (PlanCut).
        const int PlanBlocks = 0, PlanBare = 1, PlanCut = 2;

        class StepMove
        {
            public int Kind, H;
            public BlockPos From, To;
        }

        class StepPlan
        {
            public readonly List<StepMove> Moves = new List<StepMove>();
            public int Pillar, Hanging;              // blocks a pillar spends; blocks a hanging column needs at hand
            public string Why;                       // when none
            public bool There;                       // none wanted: the start is the place
            public bool Partial;                     // only out through a door whose doorstep is dug first: searched anew past it
        }

        /// <summary>A small binary heap of node indices by cost (the game's compiler takes no SortedSet in a signature).</summary>
        sealed class StepHeap
        {
            readonly List<double> f = new List<double>();
            readonly List<int> n = new List<int>();
            public int Count => n.Count;

            public void Push(double cost, int node)
            {
                f.Add(cost);
                n.Add(node);
                int i = n.Count - 1;
                while (i > 0)
                {
                    int p = (i - 1) / 2;
                    if (f[p] <= f[i]) break;
                    Swap(i, p);
                    i = p;
                }
            }

            public int Pop()
            {
                int top = n[0], last = n.Count - 1;
                Swap(0, last);
                f.RemoveAt(last);
                n.RemoveAt(last);
                int i = 0;
                while (true)
                {
                    int l = 2 * i + 1, r = l + 1, m = i;
                    if (l < n.Count && f[l] < f[m]) m = l;
                    if (r < n.Count && f[r] < f[m]) m = r;
                    if (m == i) break;
                    Swap(i, m);
                    i = m;
                }
                return top;
            }

            void Swap(int a, int b)
            {
                double tf = f[a]; f[a] = f[b]; f[b] = tf;
                int tn = n[a]; n[a] = n[b]; n[b] = tn;
            }
        }

        /// <summary>The cell the bot stands in for a search: its feet, or a standable cell right round them.</summary>
        BlockPos StepStart()
        {
            BlockPos c = FeetCell(bot.ServerPos.XYZ);
            if (Standable(c)) return c;
            BlockPos body = BodyFeet();
            if (Standable(body)) return body;
            foreach (int dy in new[] { 0, 1, -1 })
            {
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = body.AddCopy(f).Up(dy);
                    if (Standable(n) && HorizDist(Center(n), bot.ServerPos.XYZ) < 1.0) return n;
                }
            }
            // Up on something one does not step onto (a fence, a trough: Standable says no): where it is all the same, so
            // the way down from it can be looked for.
            if (bot.OnGround && Free(c) && Free(c.UpCopy()) && !Free(c.DownCopy())) return c;
            return null;
        }

        /// <summary>
        /// The cheapest way from the bot to the target with walking and steps (see the class); result[0] is the plan, or a plan
        /// with only Why set. A search of its own over the cells round the two (12 to 48 blocks past them), some 8 ms of it
        /// a tick, so the server keeps ticking. mode: PlanBlocks, PlanBare or PlanCut (what it may use, see there).
        /// </summary>
        IEnumerable<object> PlanSteps(Vec3d target, double near, StepPlan[] result, int mode = PlanBlocks)
        {
            BlockPos start = StepStart();
            if (start == null)
            {
                result[0] = new StepPlan { Why = "I do not stand anywhere firm at " + P(bot.ServerPos.XYZ) };
                yield break;
            }
            int tx = (int)Math.Floor(target.X), tz = (int)Math.Floor(target.Z), ty = (int)Math.Floor(target.Y + 0.01);
            // Room round the two for a way round: half the distance (12 to 48 blocks). 18.10 Твердислав, 93 m from the centre
            // of Смоляной Бор in a hollow under a cliff: the way on foot went 37 m west round a ridge, past a box of 12 — «no way
            // there even with steps (484 cells looked over)», while the game's search gave up at its 8000 cells on the meadow.
            int pad = Math.Max(12, Math.Min(48, (int)(HorizDist(Center(start), target) / 2)));
            // With no blocks the way back is often round about — to the steps it climbed by, 30 m off on 20.10 (e402).
            if (mode != PlanBlocks) pad = Math.Max(pad, 32);
            int x1 = Math.Min(start.X, tx) - pad, x2 = Math.Max(start.X, tx) + pad, z1 = Math.Min(start.Z, tz) - pad, z2 = Math.Max(start.Z, tz) + pad;
            for (int i = 0; i < 40 && LoadArea(x1, z1, x2, z2) > 0; i++) yield return 0.25;
            int y1 = Math.Min(start.Y, ty) - StepMaxDown, y2 = Math.Max(start.Y, ty) + StepMaxUp + 4;
            double reach = Math.Max(1.5, near + 0.5);
            var cells = new List<BlockPos>();
            var cost = new List<double>();
            var parent = new List<int>();
            var kind = new List<int>();
            var height = new List<int>();
            var index = new Dictionary<long, int>();
            var closed = new HashSet<int>();
            var heap = new StepHeap();
            var cutOk = new Dictionary<long, bool>();
            System.Func<BlockPos, double> h = p => Math.Sqrt(Sq(p.X + 0.5 - target.X) + Sq(p.Z + 0.5 - target.Z));
            IBlockAccessor fireBa = sapi.World.BlockAccessor;
            System.Action<BlockPos, double, int, int, int> add = (p, g, from, k, hh) =>
            {
                if (p.X < x1 || p.X > x2 || p.Z < z1 || p.Z > z2 || p.Y < y1 || p.Y > y2) return;
                // Never through a fire (a lit firepit, a burning pit kiln's pit, a charcoal pit), and dearer right by one
                // (07.11 «Брод» №40: Будимир's own way to the cellar went down the burning kiln's pit, 17.7 → 6.6 health).
                if (from >= 0)
                {
                    if (FireAt(fireBa, p.X, p.Y, p.Z) || FireAt(fireBa, p.X, p.Y - 1, p.Z)) return;
                    foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                        if (FireAt(fireBa, p.X + f.Normali.X, p.Y, p.Z + f.Normali.Z)) { g += 4; break; }
                }
                long key = Key(p);
                int i;
                if (index.TryGetValue(key, out i))
                {
                    if (closed.Contains(i) || cost[i] <= g) return;
                    cost[i] = g;
                    parent[i] = from;
                    kind[i] = k;
                    height[i] = hh;
                }
                else
                {
                    i = cells.Count;
                    index[key] = i;
                    cells.Add(p);
                    cost.Add(g);
                    parent.Add(from);
                    kind.Add(k);
                    height.Add(hh);
                }
                heap.Push(g + h(p), i);
            };
            add(start, 0, -1, 0, 0);
            // A jump down a drop the fall leaves it alive from (the game's fall damage: about the height less 3.5), at least
            // 3 health kept: the last way, dearest of all (21.10 lab: Любава on a ledge 9 over the ground, her pillar two
            // cells off, one block in her bag — a column down wanted three, and a player would have jumped).
            int maxDrop = Math.Min(14, (int)Math.Floor(3.5 + Health() - 3.0));
            // A goal one stands in is reached where the walk counts it reached: on its level, or a level off only within `near`
            // (22.10 e446 Клод: a block under the goal and 0.7 m aside was «there as I see it», 1.25 m off with near 1.2, and the
            // walk the rest found «no path» — the step up to it had no room over the head). A thing one walks up to (a block,
            // a chest) as before: near it, up to a level and a half off.
            bool standGoal = Standable(new BlockPos(tx, ty, tz, 0));
            int goal = -1, expanded = 0;
            // A door whose far doorstep is filled with ground (ChokedDoorstep): the first cell beside one, its door and doorstep.
            int choked = -1;
            BlockPos chokedFar = null;
            var slice = System.Diagnostics.Stopwatch.StartNew();
            TickWatch.Where("steps");
            while (heap.Count > 0 && expanded < StepPlanNodes)
            {
                TickWatch.Count++;
                int ci = heap.Pop();
                if (closed.Contains(ci)) continue;
                closed.Add(ci);
                BlockPos c = cells[ci];
                double g = cost[ci];
                double hd = HorizDist(Center(c), target), dy = c.Y - target.Y;
                if (hd <= reach && Math.Abs(dy) <= 1.5 && (!standGoal || c.Y == ty || Math.Sqrt(hd * hd + dy * dy) <= near))
                {
                    goal = ci;
                    break;
                }
                // Some 8 ms of it a tick: the server goes on ticking for everyone (a cell looked over is a few dozen block reads).
                if (++expanded % 20 == 0 && slice.ElapsedMilliseconds >= 8)
                {
                    yield return null;
                    slice.Restart();
                }
                bool free = Free(c);
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f);
                    // A walker: level, a step up of one, a drop of up to three.
                    if (Standable(n)) add(n, g + (DeepAt(n) ? 3 : 1), ci, MoveWalk, 0);
                    else if (!Free(n) && Standable(n.UpCopy()) && Free(c.UpCopy(2))) add(n.UpCopy(), g + 1.3, ci, MoveWalk, 0);
                    else if (Free(n) && Free(n.UpCopy()))
                    {
                        for (int k = 1; k <= 3; k++)
                        {
                            BlockPos d = n.DownCopy(k);
                            if (Standable(d))
                            {
                                add(d, g + 1 + 0.3 * k, ci, MoveWalk, 0);
                                break;
                            }
                            if (!Free(d)) break;
                        }
                        // (a straight fall: the three cells under the edge open, then free air to ground it stands on)
                        bool open = Free(n.DownCopy()) && Free(n.DownCopy(2)) && Free(n.DownCopy(3));
                        for (int k = 4; open && k <= maxDrop; k++)
                        {
                            BlockPos d = n.DownCopy(k);
                            if (sapi.World.BlockAccessor.GetBlock(d, BlockLayersAccess.Fluid).Id != 0) break;
                            if (Standable(d))
                            {
                                add(d, g + 40 + 4 * k, ci, MoveDrop, k);
                                break;
                            }
                            if (!Free(d)) break;
                        }
                    }
                }
                // Through a door or gate it may use, to its far side: opened, gone through and shut behind, as a player goes
                // out of a room (PassDoor). A shut door is a wall to the cells above (not Free): 16.11 «Проба» e150 Ярополк
                // in the cellar he had just built round himself, its door shut, the stair outside it a shaft of three with
                // no step — «no way there even with steps (8 cells looked over)», the room's floor alone, to every walk
                // and twice to unstuck, while a pillar of two from his 103 blocks of soil outside the door was the way up.
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    foreach (BlockPos d in new[] { c.AddCopy(f), c.AddCopy(f).UpCopy() })
                    {
                        bool opened;
                        if (!IsDoor(d, out opened)) continue;
                        BlockPos sa, sb;
                        if (DoorForbidden(d, false)) break;
                        if (DoorSides(d, out sa, out sb))
                        {
                            BlockPos far = SameCell(sa, c) ? sb : SameCell(sb, c) ? sa : null;
                            if (far != null && DoorBetween(c, far) != null) add(far, g + 3, ci, MoveDoor, 0);
                        }
                        // Its far doorstep filled with ground — soil, gravel, a step someone left there: dug open from the
                        // doorway, as a player digs out the ground in front of his door (16.11 «Проба» e152: Василиса climbed out
                        // of the shaft by the cellar's door on two blocks of soil, and Ярополк inside, the door now opening onto
                        // soil and the room under a stone roof, was shut in for 20 minutes — «8 cells looked over» to every walk
                        // and unstuck). Only when nothing else gets out: the way past it is searched anew once it is dug.
                        else if (choked < 0 && d.Y == c.Y && InWallAcross(d, f) && ChokedDoorstep(d.AddCopy(f)))
                        {
                            choked = ci;
                            chokedFar = d.AddCopy(f);
                        }
                        break;
                    }
                }
                // Up a slope with no block at hand: a step cut into it — one forward and one up, the ground there dug out for
                // the body and a block over the head here, as a player cuts his stairs up a hillside (20.10: «научи
                // тело вырубать ступени в склоне любой высоты»). Chained, any height; walked again by anyone afterwards, no
                // block spent. Only what it can dig with what it carries (rock wants a pickaxe: CutOk).
                if (!DeepAt(c) && WorkBlocked(c, null) == null)
                {
                    foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                    {
                        BlockPos n = c.AddCopy(f), up = n.UpCopy();
                        if (Free(n)) continue;                          // nothing to step onto
                        // A step the walker takes; one up with no room over the head here (a hollow under an overhang, e446)
                        // is cut too: the block over the head dug, as a player does.
                        if (Standable(up) && Free(c.UpCopy(2))) continue;
                        if (CutBefore(ci, n, cells, parent, kind)) continue;   // its floor is the head room of a step cut below
                        int cut = 0;
                        bool ok = true;
                        foreach (BlockPos q in new[] { c.UpCopy(2), up, up.UpCopy() })
                        {
                            if (Free(q)) continue;
                            bool qk;
                            long qkey = Key(q);
                            // Gravel or sand right over a cell dug comes down into the step (and onto the head) — unless that
                            // cell is dug first itself (CutUp digs top down).
                            if (!cutOk.TryGetValue(qkey, out qk)) cutOk[qkey] = qk = CutOk(q);
                            if (qk && qkey != Key(up) && Falls(sapi.World.BlockAccessor.GetBlock(q.UpCopy(), BlockLayersAccess.Solid))) qk = false;
                            if (!qk)
                            {
                                ok = false;
                                break;
                            }
                            cut++;
                        }
                        if (ok && cut > 0) add(up, g + 3 + 2 * cut + (SettlementCore(c) ? 30 : 0), ci, MoveCutUp, cut);
                    }
                }
                // Down one's own pillar (temporary steps a bot left): the block under the feet dug out.
                StepBlock under = free ? StepAt(c.DownCopy()) : null;
                if (under != null && !under.Keep && !Free(c.DownCopy(2))) add(c.DownCopy(), g + 2, ci, MoveDigOwn, 1);
                // The moves with blocks: from firm natural ground under the open sky only (not a roof, a wall top, a road's edge).
                // A layer of snow in the cell is stood on and built over (it is replaced).
                if (!NaturalGround(c.DownCopy()) || !SkyOver(c, false) || DeepAt(c) || WorkBlocked(c, null) != null) continue;
                if (mode == PlanCut)
                {
                    // Down a drop with no block at hand: the ground under the feet at the edge dug out a block at a time,
                    // the bot going down with it, as a player cuts his way down a cliff; then a step off onto the ground
                    // below. A scar in the land: dearer than a walk round or one's own steps taken back, dearer still in
                    // the middle of a village.
                    foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                    {
                        BlockPos n = c.AddCopy(f);
                        if (!Free(n) || !Free(n.UpCopy())) continue;
                        int k = 0;
                        for (int kk = 1; kk <= StepMaxDown; kk++)
                        {
                            BlockPos d = n.DownCopy(kk);
                            if (sapi.World.BlockAccessor.GetBlock(d, BlockLayersAccess.Fluid).Id != 0) break;
                            if (Standable(d))
                            {
                                k = kk;
                                break;
                            }
                            if (!Free(d)) break;
                        }
                        if (k < 4 || !CutColumn(c, k, cutOk)) continue;
                        add(n.DownCopy(k), g + 8 + 4 * k + (SettlementCore(c) ? 30 : 0), ci, MoveCutDown, k);
                    }
                }
                if (mode != PlanBlocks) continue;
                // Up: a pillar in this cell, as high as the ledge beside it.
                int room = 0;
                while (room <= StepMaxUp && Free(c.UpCopy(room + 1))) room++;
                bool road = RoadAt(c.DownCopy());
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    if (road) break;
                    BlockPos n = c.AddCopy(f);
                    for (int hh = 2; hh <= StepMaxUp && hh + 1 <= room; hh++)
                    {
                        BlockPos b = n.UpCopy(hh);
                        if (!Standable(b)) continue;
                        if (NaturalGround(b.DownCopy())) add(b, g + 5 + 2.5 * (hh - 1), ci, MovePillar, hh);
                        break;
                    }
                }
                // Down: a column hung on the edge beside, as deep as the drop.
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f);
                    if (!Free(n) || !Free(n.UpCopy()) || !SkyOver(n, false) || WorkBlocked(n, null) != null) continue;
                    for (int k = 1; k <= StepMaxDown; k++)
                    {
                        BlockPos d = n.DownCopy(k);
                        if (sapi.World.BlockAccessor.GetBlock(d, BlockLayersAccess.Fluid).Id != 0) break;
                        if (Standable(d))
                        {
                            if (k >= 4) add(d, g + 5 + 1.5 * k, ci, MoveColumn, k);
                            break;
                        }
                        if (!Free(d)) break;
                    }
                }
            }
            var plan = new StepPlan();
            if (goal < 0 && choked >= 0)
            {
                // Out through the door whose doorstep is dug first; from there the way is searched anew (StepsOver).
                goal = choked;
                plan.Partial = true;
            }
            if (goal < 0)
            {
                result[0] = new StepPlan { Why = expanded >= StepPlanNodes ? "the place is too wide to look over (" + expanded + " cells)" : "no way there even with steps (" + expanded + " cells looked over)" };
                yield break;
            }
            if (plan.Partial) plan.Moves.Add(new StepMove { Kind = MoveDoor, H = 1, From = cells[choked], To = chokedFar });
            for (int i = goal; parent[i] >= 0; i = parent[i])
                plan.Moves.Insert(0, new StepMove { Kind = kind[i], H = height[i], From = cells[parent[i]], To = cells[i] });
            foreach (StepMove m in plan.Moves)
            {
                if (m.Kind == MovePillar) plan.Pillar += m.H - 1;
                if (m.Kind == MoveColumn) plan.Hanging = 3;
            }
            if (plan.Moves.Count == 0)
            {
                plan.Why = "I am there as I see it";
                plan.There = true;
            }
            result[0] = plan;
        }

        /// <summary>
        /// The column under c cut down k blocks with what the bot carries (CutOk each; a gap of two at most, dropped
        /// through), with firm ground under its last cell — the feet end level with the ground beside the drop. Not over an
        /// overhang: 20.10 on the stand Олеся's ledge stuck out over the cliff, two blocks of gravel cut and she fell 8.
        /// known: answers already had in this search.
        /// </summary>
        bool CutColumn(BlockPos c, int k, Dictionary<long, bool> known)
        {
            int gap = 0;
            for (int i = 1; i <= k; i++)
            {
                BlockPos q = c.DownCopy(i);
                if (Free(q))
                {
                    if (++gap > 2) return false;
                    continue;
                }
                gap = 0;
                bool ok;
                long key = Key(q);
                if (!known.TryGetValue(key, out ok)) known[key] = ok = CutOk(q);
                if (!ok) return false;
            }
            return !Free(c.DownCopy(k + 1));
        }

        /// <summary>A door set in a wall across f (its two neighbours along the wall not free): one passes it going f-ward.</summary>
        bool InWallAcross(BlockPos door, BlockFacing f) => !Free(door.AddCopy(f.GetCW())) && !Free(door.AddCopy(f.GetCCW()));

        /// <summary>
        /// The doorstep at p (the cell one stands in to pass a door, at the door's foot) filled with ground the bot digs for its
        /// passage: soft ground or rock it has the tool for, or a step a bot put (not one kept for everyone); firm under it,
        /// the head's cell free or of the same. e152 (PlanSteps): a door that opens onto such ground is dug out, not a wall.
        /// </summary>
        bool ChokedDoorstep(BlockPos p)
        {
            if (Free(p) || Free(p.DownCopy())) return false;
            foreach (BlockPos q in new[] { p, p.UpCopy() })
                if (!Free(q) && !DoorstepDiggable(q)) return false;
            return true;
        }

        bool DoorstepDiggable(BlockPos q)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
            if (b == null || b.Id == 0) return true;
            StepBlock st = StepAt(q);
            if (st != null ? st.Keep : !HoleWall(b)) return false;
            if (RoadAt(q) || ba.GetBlockEntity(q) != null || WorkBlocked(q, null) != null) return false;
            if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0) return false;
            return b.RequiredMiningTier <= CarriedTier(ToolFor(b));
        }

        /// <summary>The cell q is in a door's doorstep (its feet or head cell, in front of a door set in a wall), the door's
        /// cell, or null.</summary>
        BlockPos DoorOfDoorstep(BlockPos q)
        {
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                foreach (int dy in new[] { 0, -1 })
                {
                    BlockPos d = q.AddCopy(f.Normali.X, dy, f.Normali.Z);
                    bool opened;
                    if (IsDoor(d, out opened) && InWallAcross(d, f)) return d;
                }
            return null;
        }

        /// <summary>
        /// The ground in a door's doorstep dug out from the doorway, the head's cell first (ThroughDoor, when the far side
        /// is ChokedDoorstep). ok[0]: it is open.
        /// </summary>
        IEnumerable<object> DigDoorstep(BlockPos to, BlockPos door, bool[] ok)
        {
            int dug = 0;
            foreach (BlockPos q in new[] { to.UpCopy(), to })
            {
                if (Free(q)) continue;
                string name = BlockName(q);
                var outcome = new string[2];
                foreach (object s in DigBlock(q, outcome, null, false, BreakWhy.Way)) yield return s;
                if (!Free(q))
                {
                    Progress("the doorstep of the door at " + P(door) + " stays shut: " + (outcome[1] ?? outcome[0] ?? name + " at " + P(q) + " would not dig"));
                    yield break;
                }
                dug++;
            }
            ok[0] = true;
            if (dug > 0) Progress("the door at " + P(door) + " opened onto ground: its doorstep at " + P(to) + " dug out (" + dug + " block(s))");
        }

        /// <summary>
        /// Ground the bot may cut away to get down: natural (soft ground, rock — or a step a bot put), no road, nothing in it,
        /// in no claim, nothing built within 2 blocks (builtR), no water by it; dug with bare hands or a tool it carries.
        /// </summary>
        bool CutOk(BlockPos q, bool clay = false, int builtR = 2, bool wet = false)
        {
            // wet: a pond's floor dug from its shore for blocks (DigStepBlocks underground) — the water by it is no matter there.
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
            // clay: a staircase down through the ground (Descend.cs) cuts clay and peat in its way too, as a player's does.
            string c = b?.Code?.Path ?? "";
            bool natural = HoleWall(b) || (clay && (c.StartsWith("rawclay-") || c.StartsWith("peat-")));
            if (b == null || b.Id == 0 || (!natural && StepAt(q) == null) || RoadAt(q)) return false;
            if (StepBarsMe(q)) return false;                    // another bot's step by it: its way, the guard refuses it (e11)
            if (ba.GetBlockEntity(q) != null || WorkBlocked(q, null) != null) return false;
            if (CellarShell(q) != null) return false;           // (a finished cellar's walls and roof: out by its lid — e245)
            if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0) return false;
            if (!wet) foreach (BlockFacing f in BlockFacing.ALLFACES) if (ba.GetBlock(q.AddCopy(f), BlockLayersAccess.Fluid).Id != 0) return false;
            if (b.RequiredMiningTier > CarriedTier(ToolFor(b))) return false;
            return !BuiltNear(q, builtR);
        }

        /// <summary>The best tier of the tools of that kind the bot carries (hands and bag); 0 with none or for bare hands.</summary>
        int CarriedTier(EnumTool? kind)
        {
            if (kind == null || bot == null) return 0;
            var slots = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            if (bag != null) for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            int best = 0;
            foreach (ItemSlot s in slots)
                if (s != null && !s.Empty && IsToolOf(s.Itemstack, kind.Value)) best = Math.Max(best, s.Itemstack.Collectible.GetToolTier(s));
            return best;
        }

        // ---- building them ----

        bool stepsBusy;

        /// <summary>
        /// The walk's guards against walks within walks (steps, the way over the land, a pocket, leading a beast) let go when a
        /// job ends or is set aside. They are cleared in a finally, but a walk taken step by step by hand (GetEnumerator with no
        /// Dispose) and dropped with its job never runs it: the guard stayed up till the server restarted. 14.11 «Проба» e94:
        /// Забава's goto began steps at 21:39:31 and was replaced at 21:39:34 — from then on every StepsOver and ShaftOut said
        /// nothing and did nothing, and she stood in a trench three deep for minutes («нет пути» to the kiln, the garden, the
        /// store; unstuck «stepped out 1.32 m»), while Путята in the same trench cut a step up the slope at 21:43:02 and was out.
        /// Only one job runs a bot's walk at a time (Jobs.cs FinishJob, PauseCurrent).
        /// </summary>
        void WalkGuardsReset()
        {
            stepsBusy = false;
            routeDepth = 0;
            pocketWalks = 0;
            leadDepth = 0;
            doorNest = 0;           // a door's passage dropped half way (Doors.cs DoorNest)
            handoverTarget = null;  // a give dropped half way: no neighbour stands for it any more (Receiving.cs)
        }

        /// <summary>
        /// A way with steps whose drop of four or more (a column hung and taken back, a jump, a cut down the edge) leads where
        /// the bot would not get up again: no walk back up, too few blocks for the pillar back (those carried, those cut on the
        /// way down, the soft ground at the bottom the climb would dig), no pickaxe to cut a stair up the rock. The words why,
        /// else null. 14.11 «Проба» e98: Василиса went down 9 into a shale hollow on a column of three blocks taken back after
        /// her, to hand Ярополк sticks; then 5 blocks for a pillar of 7, «no way out on foot within 12 m», and a player came to
        /// get her out. hollowRim: where one stands over it (give throws the things down from there, Items.cs).
        /// </summary>
        string NoWayBack(StepPlan plan)
        {
            int have = StepBlocksCarried(false) - plan.Pillar;
            foreach (StepMove m in plan.Moves)
            {
                if (m.Kind != MoveColumn && m.Kind != MoveDrop && m.Kind != MoveCutDown) continue;
                int drop = m.From.Y - m.To.Y;
                if (drop < 4) continue;
                int back = drop - 1;                                   // a pillar of drop-1 back up onto the edge
                int got = have + (m.Kind == MoveCutDown ? drop : 0);   // what is cut down the edge comes into the bag
                if (got >= back) continue;
                if (CarriedTier(EnumTool.Pickaxe) > 0) continue;        // a stair cut back up (Stuck.cs DigStairsOut)
                int soft = SoftForSteps(m.To, back - got);
                if (got + soft >= back) continue;
                if (PathExists(Center(m.To), Center(m.From), 1)) continue;    // a walk back up: a slope, stairs, a ladder
                hollowRefusedAt = Seconds;
                hollowRim = m.From;
                return "not going down " + drop + " at " + P(m.To) + ": no way back up from there — no walk up, no pickaxe for a stair,"
                    + " and a pillar back wants " + back + " block(s) to stand on (I have " + got + (soft > 0 ? ", " + soft + " to dig down there" : "")
                    + "); bring blocks (soil, cobblestone, logs), or go round";
            }
            return null;
        }

        /// <summary>
        /// Soft ground the climb out of the bottom of a drop would get blocks from, counted up to max: over the places a walker
        /// gets to from there (level, a step up, down up to three; 6 blocks round, 64 places), the floor under them but the
        /// one it lands on (DigStepBlocks: the top of the ground under the open sky) and their walls at head height (ClimbOut
        /// digs those by hand). Nothing built near, no one's step.
        /// </summary>
        int SoftForSteps(BlockPos at, int max)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<BlockPos, bool> soft = p =>
            {
                if (!SoftGround(ba.GetBlock(p, BlockLayersAccess.Solid))) return false;
                return StepAt(p) == null && ba.GetBlockEntity(p) == null && !BuiltNear(p);
            };
            var seen = new HashSet<long> { Key(at) };
            var counted = new HashSet<long>();
            var queue = new Queue<BlockPos>();
            queue.Enqueue(at);
            while (queue.Count > 0 && counted.Count < max)
            {
                BlockPos c = queue.Dequeue();
                BlockPos floor = c.DownCopy();
                if (!c.Equals(at) && SkyOver(c, false) && soft(floor)) counted.Add(Key(floor));
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f), to = null;
                    BlockPos head = n.UpCopy();
                    if (!Free(head) && soft(head)) counted.Add(Key(head));
                    if (Standable(n)) to = n;
                    else if (Standable(n.UpCopy()) && Free(c.UpCopy(2))) to = n.UpCopy();
                    else if (Free(n) && Free(n.UpCopy()))
                    {
                        for (int k = 1; k <= 3 && to == null; k++)
                        {
                            BlockPos d = n.DownCopy(k);
                            if (Standable(d)) to = d;
                            else if (!Free(d)) break;
                        }
                    }
                    if (to == null || Math.Abs(to.X - at.X) > 6 || Math.Abs(to.Z - at.Z) > 6 || seen.Count > 64 || !seen.Add(Key(to))) continue;
                    queue.Enqueue(to);
                }
            }
            return Math.Min(max, counted.Count);
        }

        readonly Dictionary<string, double> stepsFailed = new Dictionary<string, double>();
        readonly Dictionary<string, int> stepsRounds = new Dictionary<string, int>();

        /// <summary>
        /// Where a walk to target finds no way or is stuck: steps from the bag along the cheapest way with them (see the class).
        /// did[0]: steps were built or taken and the bot stands past them (the walk tries again from there). Fails with what it
        /// needs when blocks are short; says nothing when steps would not help.
        /// </summary>
        /// <summary>
        /// The rounds' table grown past 64: the other jobs' rounds go first, the current job's stay — a clear of all of it
        /// reset the 4-round cap mid-chain (a walk of this job re-entering StepsOver after a dug doorstep, e152). Still too
        /// big (one job with many targets): only this target's count is kept.
        /// </summary>
        void TrimStepsRounds(string roundKey)
        {
            string mine = (job?.Id ?? "") + ">";
            var drop = new List<string>();
            foreach (string k in stepsRounds.Keys) if (!k.StartsWith(mine, StringComparison.Ordinal)) drop.Add(k);
            foreach (string k in drop) stepsRounds.Remove(k);
            if (stepsRounds.Count <= 64) return;
            int keep;
            bool had = stepsRounds.TryGetValue(roundKey, out keep);
            stepsRounds.Clear();
            if (had) stepsRounds[roundKey] = keep;
        }

        IEnumerable<object> StepsOver(Vec3d target, double near, bool[] did)
        {
            if (stepsBusy || bot == null || !bot.Alive || bot.MountedOn != null || InDeepWater()) yield break;
            string word = StepsWord();
            if (word == "off" || word == "no" || word == "false") yield break;
            if (HorizDist(bot.ServerPos.XYZ, target) > 96) yield break;
            BlockPos here = BodyFeet();
            string key = here.X + "," + here.Y + "," + here.Z + ">" + (int)Math.Floor(target.X) + "," + (int)Math.Floor(target.Y) + "," + (int)Math.Floor(target.Z);
            string roundKey = (job?.Id ?? "") + ">" + (int)Math.Floor(target.X) + "," + (int)Math.Floor(target.Z);
            double when;
            if (stepsFailed.TryGetValue(key, out when) && Seconds - when < 60) yield break;
            int rounds;
            stepsRounds.TryGetValue(roundKey, out rounds);
            if (rounds >= 4) yield break;
            if (stepsRounds.Count > 64) TrimStepsRounds(roundKey);
            stepsRounds[roundKey] = rounds + 1;
            var res = new StepPlan[1];
            // The search's own time, tick by tick (what it takes from the server's ticks), for the log.
            var clock = new System.Diagnostics.Stopwatch();
            int ticks = 0;
            long most = 0;
            IEnumerator<object> search = PlanSteps(target, near, res).GetEnumerator();
            while (true)
            {
                long before = clock.ElapsedMilliseconds;
                clock.Start();
                bool more = search.MoveNext();
                clock.Stop();
                most = Math.Max(most, clock.ElapsedMilliseconds - before);
                ticks++;
                if (!more) break;
                yield return search.Current;
            }
            string took = " (search " + clock.ElapsedMilliseconds + " ms in " + ticks + " tick(s), at most " + most + " ms a tick)";
            StepPlan plan = res[0];
            if (plan == null || plan.Moves.Count == 0)
            {
                if (stepsFailed.Count > 100) stepsFailed.Clear();
                stepsFailed[key] = Seconds;
                if (plan?.Why != null) Progress("steps to " + P(target) + ": " + plan.Why + took);
                // There already as the search sees it: no way up wanted (22.10 e439 on the stand: descend's last metre to a
                // chamber 30 under the land, «I am there as I see it», then up a pillar of 11 to the land and away).
                if (plan != null && plan.There)
                {
                    // There as the search sees it, yet not as the body stands: on the rim of a hole a block deep, its middle
                    // over the hole and its side still resting on the next block (19.11 «Проба» e240: the first block of the
                    // shaft at find #23 dug, «I am there as I see it», «no path», and the dig gave the vein up — «жила не
                    // пускает вниз»). A shuffle to the cell's middle, as a player steps off the edge: the body drops in.
                    foreach (object s in OffTheRim(target, near, did)) yield return s;
                    yield break;
                }
                // The target itself under the ground near by: its way is down here, not over the land — no shaft up (23.10
                // e471: Клод at 505551 82 507906 in the player's mine, a block of the vein 4 m off a floor lower, «a way up
                // … 35 cell(s) dug overhead», up the pillar toward the sky, a fall).
                var deep = new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y), (int)Math.Floor(target.Z), 0);
                if (HorizDist(bot.ServerPos.XYZ, target) <= 2 * ShaftRound && deep.Y < LandLevel(deep) - ShaftDeep) yield break;
                // Deep under the ground with no way the search sees: straight up a shaft to the sky first (DeepPit.cs),
                // the walk anew from the top.
                foreach (object s in ShaftOut(target, did)) yield return s;
                yield break;
            }
            string line = StepsLine(plan);
            Progress("no walk to " + P(target) + ": " + line);
            Log("steps to " + P(target) + " from " + P(here) + ": " + line + took);
            stepsBusy = true;
            try
            {
                // Blocks first, counted for the whole way: the pillars' and three at hand for a hanging column.
                int need = plan.Pillar + plan.Hanging;
                // Short of them: a way with none first — back down the steps it climbed by, taken back, as a player goes
                // back the way he came (20.10 e402: Олеся on a ledge 10 blocks over Смоляной Бор, her two pillars from the
                // village 30 m off; the search took the column down the cliff, three blocks she had not, «I need 3
                // block(s)… have 0» to every walk for 15 minutes). Then blocks dug round about; then, still short, the
                // ground at the edge cut away under the feet.
                for (int round = 0; round < 2 && (StepBlocksCarried(false) < need || StepBlocksCarried(true) < plan.Hanging); round++)
                {
                    if (round == 1) foreach (object s in DigStepBlocks(need, plan.Hanging, plan)) yield return s;
                    if (StepBlocksCarried(false) >= need && StepBlocksCarried(true) >= plan.Hanging) break;
                    var bare = new StepPlan[1];
                    foreach (object s in PlanSteps(target, near, bare, round == 0 ? PlanBare : PlanCut)) yield return s;
                    if (bare[0] == null || bare[0].Moves.Count == 0) continue;
                    plan = bare[0];
                    need = 0;
                    line = StepsLine(plan);
                    Progress("no blocks to stand on in my bag" + LooseStonesNote() + ": " + line);
                    Log("steps to " + P(target) + " with no blocks: " + line);
                }
                int have = StepBlocksCarried(false), hangHave = StepBlocksCarried(true);
                if (have < need || hangHave < plan.Hanging)
                {
                    // Not remembered as no way: with blocks brought or dug the next walk builds them.
                    throw new TaskFail("no path to " + P(target) + " on foot; " + line + ": I need " + need + " block(s) to stand on (soil, gravel, sand, "
                        + "cobblestone, rock, stone path, logs" + (plan.Hanging > 0 ? "; " + plan.Hanging + " of them not gravel or sand" : "") + ") and have "
                        + have + LooseStonesNote() + " — dig soil (dig), or bring them, then go again", "no_item");
                }
                // Not down a drop it would not get back up from, as a player does not jump into a hole with no way out (e98).
                string trap = NoWayBack(plan);
                if (trap != null)
                {
                    Log("steps to " + P(target) + ": " + trap);
                    throw new TaskFail(trap, "hazard");
                }
                // The walks in between along the way found (the game's own way failed or there was none): point by point.
                var leg = new List<BlockPos>();
                StepMove lastWalk = null;
                foreach (StepMove m in plan.Moves)
                {
                    if (m.Kind == MoveWalk)
                    {
                        leg.Add(m.To);
                        lastWalk = m;
                        continue;
                    }
                    if (m.Kind == MoveDoor)
                    {
                        foreach (object s in WalkLeg(leg)) yield return s;
                        leg.Clear();
                        lastWalk = null;
                        BlockPos door = DoorBetween(m.From, m.To);
                        if (door == null) throw new TaskFail("the door between " + P(m.From) + " and " + P(m.To) + " is gone");
                        foreach (object s in PassDoor(door, m.From, m.To)) yield return s;
                        if (HorizDist(bot.ServerPos.XYZ, Center(m.To)) > 1.2)
                            throw new TaskFail("the door at " + P(door) + " did not let me through to " + P(m.To) + " (at " + P(bot.ServerPos.XYZ) + ")");
                        continue;
                    }
                    // Onto the top of a step one wide over a drop (a pillar left standing) to take it down: walked to the edge
                    // beside it, then a slow step onto its middle — a walk overshoots a block one wide and drops off the far side.
                    BlockPos edge = null;
                    if (m.Kind == MoveDigOwn && lastWalk != null && leg.Count > 0 && SameCell(leg[leg.Count - 1], m.From) && !SameCell(BodyFeet(), m.From))
                    {
                        edge = lastWalk.From;
                        leg.RemoveAt(leg.Count - 1);
                    }
                    foreach (object s in WalkLeg(leg)) yield return s;
                    leg.Clear();
                    lastWalk = null;
                    if (edge != null) foreach (object s in OntoPillar(edge, m.From)) yield return s;
                    else foreach (object s in StepToFoot(m.From)) yield return s;
                    if (m.Kind == MovePillar)
                    {
                        // A staircase one walks up and down again, kept for everyone, wherever the ground takes one; the
                        // blocks it wants over the pillar's dug round about. A pillar only where no staircase goes, or
                        // steps=temp (20.10: «не делают ступеньки по которым можно будет забраться и спуститься,
                        // строят фактически под себя… а потом если снова падают, снова не могут пройти по тем же местам»).
                        bool stair = false;
                        StairShape sh = word == "temp" ? null : StairFor(m);
                        if (sh != null)
                        {
                            if (StepBlocksCarried(false) < sh.Total)
                            {
                                var guard = new StepPlan();           // the staircase's own ground is not dug for its blocks
                                guard.Moves.AddRange(plan.Moves);
                                foreach (BlockPos c in sh.Cols) guard.Moves.Add(new StepMove { Kind = MoveWalk, From = c, To = c });
                                guard.Moves.Add(new StepMove { Kind = MoveWalk, From = sh.Foot, To = sh.Foot });
                                foreach (object s in DigStepBlocks(sh.Total, 0, guard)) yield return s;
                            }
                            var built = new bool[1];
                            foreach (object s in StairUp(m, built)) yield return s;
                            stair = built[0];
                        }
                        if (!stair) foreach (object s in PillarTo(m)) yield return s;
                        StepCrossed(m.From);
                    }
                    else if (m.Kind == MoveColumn)
                    {
                        foreach (object s in ColumnDown(m)) yield return s;
                        StepCrossed(m.To);
                    }
                    else if (m.Kind == MoveDigOwn)
                    {
                        var ok = new bool[1];
                        foreach (object s in TakeStepUnderFeet(m.To, ok)) yield return s;
                        if (!ok[0]) throw new TaskFail("could not dig the step under my feet at " + P(m.From.DownCopy()) + " to get down");
                    }
                    else if (m.Kind == MoveCutDown)
                    {
                        foreach (object s in CutDown(m)) yield return s;
                    }
                    else if (m.Kind == MoveCutUp)
                    {
                        foreach (object s in CutUp(m)) yield return s;
                        StepCrossed(m.From);
                    }
                    else if (m.Kind == MoveDrop)
                    {
                        foreach (object s in DropDown(m)) yield return s;
                    }
                }
                foreach (object s in WalkLeg(leg)) yield return s;
            }
            finally
            {
                stepsBusy = false;
            }
            did[0] = true;
            Log("past the steps to " + P(target) + ", now at " + P(bot.ServerPos.XYZ));
            // Out through a door whose doorstep was dug (e152): the way on from there, looked for anew (the rounds bound it).
            if (plan.Partial && bot != null && bot.Alive && HorizDist(bot.ServerPos.XYZ, target) > near)
            {
                var on = new bool[1];
                foreach (object s in StepsOver(target, near, on)) yield return s;
            }
        }

        /// <summary>The bot's own temporary step blocks within r (horizontally), as cells.</summary>
        List<BlockPos> OwnTempSteps(Vec3d around, double r)
        {
            StepsLoad();
            var list = new List<BlockPos>();
            foreach (StepBlock s in stepBlocks.ToArray())
            {
                if (s.Keep || s.Bot != (def?.Id ?? 0) || Math.Sqrt(Sq(s.X + 0.5 - around.X) + Sq(s.Z + 0.5 - around.Z)) > r) continue;
                var p = new BlockPos(s.X, s.Y, s.Z, 0);
                if (StepAt(p) != null) list.Add(p);
            }
            return list;
        }

        /// <summary>
        /// Going down from beside a pillar of its own (it climbed up there): down the pillar, digging it out under the feet,
        /// the blocks back in the bag — not a jump past it that leaves it standing. Only when the target lies down there.
        /// </summary>
        IEnumerable<object> DownOwnPillar(Vec3d target)
        {
            if (stepsBusy || bot == null || !bot.Alive || bot.MountedOn != null || !bot.OnGround) yield break;
            Vec3d me = bot.ServerPos.XYZ;
            BlockPos topCell = null;
            foreach (BlockPos p in OwnTempSteps(me, 5))
            {
                // The top of a column of them, with room to stand on it, a little under the bot's feet.
                if (StepAt(p.UpCopy()) != null || !Standable(p.UpCopy())) continue;
                if (me.Y < p.Y + 0.9 || me.Y > p.Y + 3.1 || target.Y > p.Y - 0.5) continue;
                // Standing on its top already (climbed out of a hole onto it): not a pillar to step onto from an edge — 20.10
                // e402 Олеся on hers at 504854 126 514898, «could not get onto my pillar … stuck on the way to the edge» six
                // times in 16 s; whether taking it down leads on is the walk's search's to say (StepsOver).
                if ((int)Math.Floor(me.X) == p.X && (int)Math.Floor(me.Z) == p.Z && me.Y < p.Y + 1.6) continue;
                if (StepAt(p.DownCopy()) == null && Free(p.DownCopy(2))) continue;            // a single block: no pillar
                Vec3d foot = new Vec3d(p.X + 0.5, p.Y, p.Z + 0.5);
                if (HorizDist(foot, target) > HorizDist(me, target) + 4) continue;
                if (topCell == null || HorizDist(me, Center(p)) < HorizDist(me, Center(topCell))) topCell = p;
            }
            if (topCell == null) yield break;
            stepsBusy = true;
            try
            {
                Progress("down my own pillar at " + P(topCell) + ", taking it back");
                // To the edge beside it first (firm ground up there), then a slow step onto its middle: a walk overshoots a
                // block one wide and drops off the far side (18.10 on the stand: 5 blocks down past the pillar).
                BlockPos edge = null;
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    for (int dy = 1; dy <= 3; dy++)
                    {
                        BlockPos n = topCell.AddCopy(f).UpCopy(dy);
                        if (!Standable(n) || StepAt(n.DownCopy()) != null) continue;
                        if (edge == null || HorizDist(me, Center(n)) < HorizDist(me, Center(edge))) edge = n;
                        break;
                    }
                }
                string fail = edge == null ? "no firm ground beside it to step onto it from" : null;
                IEnumerator<object> go = (edge == null ? (IEnumerable<object>)new object[0] : OntoPillar(edge, topCell.UpCopy())).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!go.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return go.Current;
                }
                if (fail != null)
                {
                    Progress("could not get onto my pillar at " + P(topCell) + ": " + Clip(fail, 100));
                    yield break;
                }
                for (int guard = 0; guard < StepMaxUp + 8; guard++)
                {
                    var under = new BlockPos(topCell.X, (int)Math.Floor(bot.ServerPos.Y + 0.01) - 1, topCell.Z, 0);
                    if (StepAt(under) == null) break;
                    foreach (object s in CenterOn(Center(under.UpCopy()))) yield return s;
                    var ok = new bool[1];
                    foreach (object s in TakeStepUnderFeet(under, ok)) yield return s;
                    if (!ok[0]) break;
                }
            }
            finally
            {
                stepsBusy = false;
            }
        }

        /// <summary>
        /// Arrived down beside its own temporary steps (within 5 m, the feet no higher than their foot): dug out top down and
        /// picked up, as a player takes the pillar he climbed by back once down.
        /// </summary>
        IEnumerable<object> TidySteps()
        {
            if (stepsBusy || bot == null || !bot.Alive || !bot.OnGround) yield break;
            Vec3d me = bot.ServerPos.XYZ;
            List<BlockPos> mine = OwnTempSteps(me, 5);
            if (mine.Count == 0) yield break;
            int foot = int.MaxValue;
            foreach (BlockPos p in mine) foot = Math.Min(foot, p.Y);
            if (me.Y > foot + 1.1) yield break;                        // up there: they are its way down
            mine.Sort((a, b) => b.Y.CompareTo(a.Y));
            stepsBusy = true;
            int taken = 0;
            try
            {
                HashSet<long> lying = LyingAround(me, 8);
                foreach (BlockPos p in mine)
                {
                    if (StepAt(p) == null) continue;
                    var dug = new string[2];
                    foreach (object s in DigBlock(p, dug, () => StepAt(p) == null ? "not a step a bot put" : null, false, BreakWhy.Own)) yield return s;
                    Block now = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
                    if (now.Id != 0 && now.Replaceable < 6000) break;
                    StepTaken(p);
                    taken++;
                }
                yield return 0.6;
                var swept = new string[2];
                foreach (object s in SweepUp(lying, bot.ServerPos.XYZ, 6, swept)) yield return s;
            }
            finally
            {
                stepsBusy = false;
            }
            if (taken > 0) Progress("took back " + taken + " step block(s) of mine here");
        }

        string StepsLine(StepPlan plan)
        {
            var parts = new List<string>();
            var doors = new List<string>();
            int walked = 0;
            foreach (StepMove m in plan.Moves)
            {
                if (m.Kind == MoveWalk) walked++;
                else if (m.Kind == MoveDoor) doors.Add((m.H == 1 ? "the ground in the doorstep at " + P(m.To) + " dug out and " : "")
                    + "through the door at " + P(DoorBetween(m.From, m.To) ?? m.From) + (m.H == 1 ? ", the way on looked for from there" : ""));
                else if (m.Kind == MovePillar) parts.Add("up " + m.H + " at " + P(m.From) + " (a pillar of " + (m.H - 1) + ")");
                else if (m.Kind == MoveColumn) parts.Add("down " + m.H + " at " + P(m.To));
                else if (m.Kind == MoveDigOwn) parts.Add("down a step left at " + P(m.To));
                else if (m.Kind == MoveCutDown) parts.Add("down " + m.H + " cut at " + P(m.From) + " (the ground under my feet dug away)");
                else if (m.Kind == MoveCutUp) parts.Add("a step cut up into the slope at " + P(m.To));
                else if (m.Kind == MoveDrop) parts.Add("a jump down " + m.H + " at " + P(m.From) + " (hurts about " + Math.Max(0, m.H - 3) + ")");
            }
            string through = doors.Count > 0 ? ", " + string.Join(", ", doors.ToArray()) : "";
            if (parts.Count == 0) return "a way on foot I found myself" + through + ", " + walked + " cells (the game's way failed)";
            return "steps from my bag: " + string.Join(", ", parts.ToArray()) + "; " + walked + " cells on foot" + through;
        }

        /// <summary>The door or gate between two cells on either side of it (a door move of the search), or null.</summary>
        BlockPos DoorBetween(BlockPos a, BlockPos b)
        {
            if (a == null || b == null) return null;
            int x = (a.X + b.X) / 2, z = (a.Z + b.Z) / 2;
            bool opened;
            foreach (int y in new[] { a.Y, a.Y + 1, b.Y, b.Y + 1 })
            {
                var d = new BlockPos(x, y, z, 0);
                if (IsDoor(d, out opened)) return d;
            }
            return null;
        }

        /// <summary>
        /// A stretch of the way found, walked through points on it: every few cells and at each step up or down, so the walk
        /// takes this way and not one it failed on.
        /// </summary>
        IEnumerable<object> WalkLeg(List<BlockPos> cells)
        {
            if (cells.Count == 0) yield break;
            var points = new List<BlockPos>();
            var takeoff = new List<bool>();
            int last = -1;
            for (int i = 0; i < cells.Count; i++)
            {
                bool climbs = i + 1 < cells.Count && cells[i + 1].Y != cells[i].Y;
                if (i == cells.Count - 1 || climbs || (i > 0 && cells[i].Y != cells[i - 1].Y) || i - last >= 4)
                {
                    points.Add(cells[i]);
                    takeoff.Add(climbs && cells[i + 1].Y > cells[i].Y);
                    last = i;
                }
            }
            for (int i = 0; i < points.Count; i++)
            {
                bool end = i == points.Count - 1;
                Vec3d p = Center(points[i]);
                string fail = null;
                // The cell a step up is taken from, right into it: the way found steps up only from where the head has room
                // (PlanSteps: two free over the feet), and a metre short the body stood in the cell beside it under the low
                // ceiling — 22.10 18:53 Клод in his silver working two blocks high, the way up a stair one wide out of it:
                // stopped a metre off the cell with room, the step up from under the rock taken for no way, «the way I found
                // failed at 511848 104 511458» ten times; the player walked up it.
                IEnumerator<object> walk = WalkTo(p, end ? 0.6 : takeoff[i] ? 0.35 : 1.0).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
                if (fail != null && (end || bot.ServerPos.DistanceTo(p) > 2.5))
                    throw new TaskFail("the way I found failed at " + P(points[i]) + ": " + Clip(fail, 160));
            }
        }

        /// <summary>Right onto the cell a step starts from: walked there, then to its middle.</summary>
        IEnumerable<object> StepToFoot(BlockPos cell)
        {
            Vec3d mid = Center(cell);
            BlockPos at = BodyFeet();
            if (at.X == cell.X && at.Z == cell.Z && Math.Abs(bot.ServerPos.Y - cell.Y) < 0.6 && HorizDist(bot.ServerPos.XYZ, mid) < 0.3) yield break;
            if (HorizDist(bot.ServerPos.XYZ, mid) > 1.2 || Math.Abs(bot.ServerPos.Y - cell.Y) > 0.6)
                foreach (object s in WalkTo(mid, 1.0)) yield return s;
            foreach (object s in WalkPlain(mid, 0.1)) yield return s;
            foreach (object s in CenterOn(mid)) yield return s;
            at = BodyFeet();
            if (at.X != cell.X || at.Z != cell.Z || Math.Abs(bot.ServerPos.Y - cell.Y) > 0.6)
                throw new TaskFail("could not get to the foot of the step at " + P(cell) + " (at " + P(bot.ServerPos.XYZ) + ")");
        }

        /// <summary>From the edge beside a block one wide over a drop, onto its middle: walked to the edge, then a slow step.</summary>
        IEnumerable<object> OntoPillar(BlockPos edge, BlockPos top)
        {
            foreach (object s in StepToFoot(edge)) yield return s;
            foreach (object s in CenterOn(Center(top))) yield return s;
            // Onto a top a block lower: landed first (20.10 on the stand, «could not step onto 504797 123 514876 (at …
            // 124.23 …)» — read in the drop, she stood there a moment later).
            for (double until = Seconds + 1.5; Seconds < until && (!bot.OnGround || bot.ServerPos.Y > top.Y + 0.6);) yield return null;
            BlockPos at = BodyFeet();
            if (at.X != top.X || at.Z != top.Z || Math.Abs(bot.ServerPos.Y - top.Y) > 0.6)
                throw new TaskFail("could not step onto " + P(top) + " (at " + P(bot.ServerPos.XYZ) + ")");
        }

        /// <summary>
        /// The body on the rim of a hole a block deep with its goal in the hole, right by it: its middle over the hole, its side
        /// still on the next block — the game's walk calls that «arrived» or «no path», the steps' search «I am there as I see
        /// it» (19.11 «Проба» e240: the first step of the shaft at find #23, and the vein given up as «жила не пускает вниз»;
        /// the sandbox operations/oredig-rim: the body stays up there at 0.02–0.25 into the hole). A shuffle to the hole's
        /// middle, as a player steps off the edge: down[0] when the body dropped in. Only into a cell with a floor under it.
        /// </summary>
        IEnumerable<object> OffTheRim(Vec3d target, double near, bool[] down)
        {
            if (bot == null || !bot.Alive || bot.MountedOn != null) yield break;
            double dy = bot.ServerPos.Y - target.Y;
            // (not by the distance: a block up and a quarter off is «within 0.8 + 0.25» to the walk — the rim itself)
            if (HorizDist(bot.ServerPos.XYZ, target) >= 1.2 || dy <= 0.4 || dy > 1.6) yield break;
            var cell = new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z), 0);
            if (!Free(cell) || !Standable(cell)) yield break;
            foreach (object s in CenterOn(Center(cell))) yield return s;
            for (double until = Seconds + 1.5; Seconds < until && (!bot.OnGround || bot.ServerPos.Y > cell.Y + 0.6);) yield return null;
            if (bot.ServerPos.Y < cell.Y + 0.6 && HorizDist(bot.ServerPos.XYZ, target) < 1.2)
            {
                Progress("off the rim down into " + P(cell));
                if (down != null && down.Length > 0) down[0] = true;
            }
        }

        /// <summary>
        /// On the ground in the middle of the cell, as a player shuffles to the middle of a block before building on it: a
        /// slow step or two (on the edge the body rests on the next block too, and does not drop when the one under it goes).
        /// </summary>
        IEnumerable<object> CenterOn(Vec3d mid)
        {
            double until = Seconds + 1.5;
            while (Seconds < until && !bot.OnGround) yield return null;         // a step down: land first
            TakeControls();
            try
            {
                until = Seconds + 2.5 + 4 * HorizDist(bot.ServerPos.XYZ, mid);
                while (Seconds < until && HorizDist(bot.ServerPos.XYZ, mid) > 0.1)
                {
                    EntityControls c = bot.ServerControls;
                    double dx = mid.X - bot.ServerPos.X, dz = mid.Z - bot.ServerPos.Z, len = Math.Sqrt(dx * dx + dz * dz);
                    double speed = Math.Min(WalkSpeed * 0.35, len * 0.25);
                    c.Forward = true;
                    c.WalkVector.Set(dx / len * speed, 0, dz / len * speed);
                    yield return null;
                }
            }
            finally
            {
                ReleaseControls();
            }
            yield return 0.2;
        }

        string BlockName(BlockPos p)
        {
            Block b = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
            return b == null || b.Id == 0 ? "air" : (b.Code?.Path ?? "?");
        }

        /// <summary>
        /// Leaves and plants in the cells a pillar goes up through (the feet, the head and over it): broken by hand first, as
        /// a player clears his way before he builds up under himself. 19.10 e372: Нарам stood in a pine's low branches at
        /// 504807 120 514990 — «could not put a block under my feet» three times, 40 minutes on the spot.
        /// </summary>
        IEnumerable<object> ClearPillarCells(BlockPos feet)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            bool cleared = false;
            foreach (BlockPos c in new[] { feet.Copy(), feet.UpCopy(), feet.UpCopy(2) })
            {
                Block b = ba.GetBlock(c, BlockLayersAccess.Solid);
                if (b == null || b.Id == 0 || b.Replaceable >= 6000) continue;
                if (b.BlockMaterial != EnumBlockMaterial.Leaves && b.BlockMaterial != EnumBlockMaterial.Plant) continue;
                var outcome = new string[2];
                foreach (object s in DigBlock(c, outcome, null, false, BreakWhy.Way)) yield return s;
                if (ba.GetBlock(c, BlockLayersAccess.Solid).Id == 0)
                {
                    cleared = true;
                    Progress("broke " + b.Code?.Path + " at " + P(c) + " to build up there");
                }
            }
            // (the dig may have shifted it: back onto the middle of the cell it builds up from)
            if (cleared) foreach (object s in CenterOn(Center(feet))) yield return s;
        }

        /// <summary>Up a pillar of H-1 blocks in the cell it stands in, then onto the ledge.</summary>
        IEnumerable<object> PillarTo(StepMove m)
        {
            for (int i = 0; i < m.H - 1; i++)
            {
                // On a lowered block (stone path, 15/16) the feet are inside its cell: the next block goes over it (e427).
                BlockPos feet = FeetCell(bot.ServerPos.XYZ);
                foreach (object s in ClearPillarCells(feet)) yield return s;
                ItemSlot slot = StepSlot(false);
                if (slot == null) throw new TaskFail("ran out of blocks to stand on at " + P(feet) + ", " + (m.H - 1 - i) + " more needed");
                if (!Free(feet.UpCopy(2))) throw new TaskFail("no room over my head to climb at " + P(feet) + ": " + BlockName(feet.UpCopy(2)) + " there");
                var ok = new bool[1];
                foreach (object s in PillarUp(feet, slot, ok, false)) yield return s;
                if (!ok[0]) throw new TaskFail("could not put a block under my feet at " + P(feet) + ": "
                    + (pillarRefusal ?? BlockName(feet) + " in that cell, " + BlockName(feet.DownCopy()) + " under it"));
            }
            foreach (object s in WalkPlain(Center(m.To), 0.25)) yield return s;
            if (HorizDist(bot.ServerPos.XYZ, Center(m.To)) > 0.8 || bot.ServerPos.Y < m.To.Y - 0.4)
                throw new TaskFail("up the pillar but not onto the ledge at " + P(m.To) + " (at " + P(bot.ServerPos.XYZ) + ")");
            Progress("up " + m.H + " on a pillar of " + (m.H - 1) + " at " + P(m.From) + "; now at " + P(bot.ServerPos.XYZ));
        }

        /// <summary>
        /// A step from the bag put into p as a player puts a block from the hand: within reach, against something solid.
        /// </summary>
        bool PutStep(BlockPos p, bool hanging, bool keep)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (!StepCellOk(p)) return false;
            bool leans = false;
            foreach (BlockFacing f in BlockFacing.ALLFACES) if (!Free(p.AddCopy(f))) leans = true;
            if (!leans) return false;
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5)) > Reach + 0.3) return false;
            if (SomeoneInCell(p) != null) return false;          // (a body's box in it, as the game refuses a player's block)
            ItemSlot slot = StepSlot(hanging);
            if (slot == null) return false;
            Block block = slot.Itemstack.Block;
            Block there = ba.GetBlock(p, BlockLayersAccess.Solid);
            if (there.Id != 0 && !there.IsReplacableBy(block)) return false;
            FaceTowards(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5));
            ItemStack one = slot.TakeOut(1);
            slot.MarkDirty();
            ba.SetBlock(block.BlockId, p, one);
            if (ba.GetBlock(p, BlockLayersAccess.Solid).Id != block.BlockId)
            {
                ItemStack back = PutInBag(one);
                if (back != null) sapi.World.SpawnItemEntity(back, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                return false;
            }
            ba.TriggerNeighbourBlockUpdate(p);
            if (block.Sounds != null && block.Sounds.Place.Location != null) sapi.World.PlaySoundAt(block.Sounds.Place, p, 0, null);
            StepPut(p, block, keep);
            SaveBag();
            SyncGear();
            return true;
        }

        /// <summary>
        /// Down a drop of H: a block hung on the edge's side, stood on; then, again and again, a block put under the one
        /// under the feet and that one dug out (the bot drops onto the next), till the feet are on the ground below. Every
        /// block comes back to the bag; three at hand are enough.
        /// </summary>
        IEnumerable<object> ColumnDown(StepMove m)
        {
            BlockPos top = new BlockPos(m.To.X, m.From.Y - 1, m.To.Z, 0);
            int bottom = m.To.Y;                    // the feet's level on the ground below
            for (int i = 0; i < 3 && top.Y - i >= bottom; i++)
            {
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                if (!PutStep(top.DownCopy(i), true, false))
                {
                    if (i == 0) throw new TaskFail("could not hang a block on the edge at " + P(top) + " to climb down (" + CarriedText() + ")");
                    break;
                }
            }
            // A slow step onto it (a walk overshoots a block one wide over the drop).
            foreach (object s in CenterOn(Center(top.UpCopy()))) yield return s;
            if ((int)Math.Floor(bot.ServerPos.X) != top.X || (int)Math.Floor(bot.ServerPos.Z) != top.Z)
                throw new TaskFail("could not step onto the block hung at " + P(top) + " (at " + P(bot.ServerPos.XYZ) + ")");
            for (int guard = 0; guard < StepMaxDown + 4; guard++)
            {
                int feet = (int)Math.Floor(bot.ServerPos.Y + 0.01);
                if (feet <= bottom) break;
                var under = new BlockPos(top.X, feet - 1, top.Z, 0);
                if (StepAt(under) == null) break;                       // on the ground (or someone else's block): down
                BlockPos below = under.DownCopy();
                if (Free(below))
                {
                    PlayAnim("interactstatic");
                    yield return 0.3;
                    StopAnim("interactstatic");
                    if (!PutStep(below, true, false)) throw new TaskFail("could not put a block under the step at " + P(under) + " (" + CarriedText() + ")");
                }
                foreach (object s in CenterOn(Center(under.UpCopy()))) yield return s;
                var ok = new bool[1];
                foreach (object s in TakeStepUnderFeet(under, ok)) yield return s;
                if (!ok[0]) throw new TaskFail("could not dig the step under my feet at " + P(under));
            }
            if (bot.ServerPos.Y > bottom + 0.6) throw new TaskFail("climbing down at " + P(top) + " stopped at " + P(bot.ServerPos.XYZ));
            Progress("down " + m.H + " at " + P(m.To) + " on steps I took back; now at " + P(bot.ServerPos.XYZ));
        }

        static bool SameCell(BlockPos a, BlockPos b) => a != null && b != null && a.X == b.X && a.Y == b.Y && a.Z == b.Z;

        /// <summary>
        /// Down a drop of H with no block at hand: on the edge's cell, the ground under the feet dug out (CutOk) a block at a
        /// time, the bot dropping with it, till the feet are level with the ground beside the drop; then a slow step onto it.
        /// What was dug comes into the bag (AutoCollect).
        /// </summary>
        IEnumerable<object> CutDown(StepMove m)
        {
            int bottom = m.To.Y, dug = 0;
            for (int guard = 0; guard < StepMaxDown + 6; guard++)
            {
                int feet = (int)Math.Floor(bot.ServerPos.Y + 0.01);
                if (feet <= bottom) break;
                var under = new BlockPos(m.From.X, feet - 1, m.From.Z, 0);
                if (Free(under))
                {
                    yield return 0.5;                                   // dropping through a gap in it
                    continue;
                }
                foreach (object s in CenterOn(Center(under.UpCopy()))) yield return s;
                if (!CutOk(under)) throw new TaskFail("could not cut my way down at " + P(under) + ": " + BlockName(under) + " (built, claimed, wet, or too hard for what I carry)");
                var outcome = new string[2];
                foreach (object s in DigBlock(under, outcome, null, true, BreakWhy.Way)) yield return s;
                if (!Free(under)) throw new TaskFail("could not dig the " + BlockName(under) + " under my feet at " + P(under) + " to get down: " + (outcome[1] ?? outcome[0] ?? "it stays"));
                dug++;
                yield return 0.5;                                       // the drop onto the next one
            }
            if (bot.ServerPos.Y > bottom + 0.6) throw new TaskFail("cutting my way down at " + P(m.From) + " stopped at " + P(bot.ServerPos.XYZ));
            foreach (object s in CenterOn(Center(m.To))) yield return s;
            if (HorizDist(bot.ServerPos.XYZ, Center(m.To)) > 0.9) throw new TaskFail("down the cut at " + P(m.From) + " but not off it onto " + P(m.To) + " (at " + P(bot.ServerPos.XYZ) + ")");
            Progress("down " + m.H + " cut at " + P(m.From) + " (" + dug + " block(s) dug under my feet, no blocks in my bag); now at " + P(bot.ServerPos.XYZ));
        }

        float Health()
        {
            Vintagestory.API.Datastructures.ITreeAttribute h = bot?.WatchedAttributes.GetTreeAttribute("health");
            return h == null ? 0f : h.GetFloat("currenthealth");
        }

        /// <summary>
        /// A jump down off the edge (PlanSteps MoveDrop): onto the middle of the ledge cell, a step out over the drop, the
        /// fall the game's own (its fall damage too); stops on the ground below.
        /// </summary>
        IEnumerable<object> DropDown(StepMove m)
        {
            foreach (object s in CenterOn(Center(m.From))) yield return s;
            float hp0 = Health();
            if (Math.Floor(3.5 + hp0 - 3.0) < m.H) throw new TaskFail("too weak to jump down " + m.H + " at " + P(m.From) + " (health " + hp0.ToString("0.#") + ")");
            FaceTowards(Center(m.To));
            bot.TeleportToDouble(m.To.X + 0.5, bot.ServerPos.Y, m.To.Z + 0.5);     // a step off the edge, as a player walks off it
            double until = Seconds + 6;
            while (Seconds < until)
            {
                yield return 0.25;
                if (bot == null || !bot.Alive) break;
                if (bot.OnGround && bot.ServerPos.Y < m.From.Y - 0.5) break;
            }
            yield return 0.5;
            if (bot == null || !bot.Alive) throw new TaskFail("died jumping down " + m.H + " at " + P(m.From));
            if (bot.ServerPos.Y > m.To.Y + 1.5) throw new TaskFail("jumped down at " + P(m.From) + " but caught at " + P(bot.ServerPos.XYZ));
            Progress("jumped down " + m.H + " at " + P(m.From) + " (hurt " + Math.Max(0, hp0 - Health()).ToString("0.#") + "); now at " + P(bot.ServerPos.XYZ));
        }

        /// <summary>
        /// How far and which way a place is, when it is far for one walk: 21.10 lab, Будимир went to Марфа's fire «шагах в
        /// ста», she was 2.4 km off, and «no path» told him nothing of it. Empty when near.
        /// </summary>
        string FarWords(Vec3d target)
        {
            double dx = target.X - bot.ServerPos.X, dz = target.Z - bot.ServerPos.Z, d = Math.Sqrt(dx * dx + dz * dz);
            if (d < 150) return "";
            string[] sides = { "east", "south-east", "south", "south-west", "west", "north-west", "north", "north-east" };
            int i = (int)Math.Round(Math.Atan2(dz, dx) / (Math.PI / 4));       // +X east, +Z south
            return "; it is " + (int)d + " m off to the " + sides[(i + 8) % 8] + ": too far for one walk, go there in legs";
        }

        /// <summary>
        /// Whether a step cut up earlier on this way (the chain of moves back from node) digs out q: the cell over the head
        /// where it was cut, and the body's two cells on it. 21.10 lab: Никита's stairs zigzagged back over themselves, the
        /// fourth step's floor was the head room dug for the second, and he fell into it — «could not step onto it».
        /// </summary>
        static bool CutBefore(int node, BlockPos q, List<BlockPos> cells, List<int> parent, List<int> kind)
        {
            long qk = Key(q);
            for (int j = node, n = 0; j >= 0 && parent[j] >= 0 && n < 32; j = parent[j], n++)
            {
                if (kind[j] != MoveCutUp) continue;
                BlockPos to = cells[j], from = cells[parent[j]];
                if (Key(to) == qk || Key(to.UpCopy()) == qk || Key(from.UpCopy(2)) == qk) return true;
            }
            return false;
        }

        /// <summary>
        /// A step cut up into a slope (PlanSteps MoveCutUp): over the head here, then the body's two cells one forward and one
        /// up dug out, as a player digs his stairs up a hillside; then the step up onto it. What was dug comes into the bag.
        /// </summary>
        IEnumerable<object> CutUp(StepMove m)
        {
            int dug = 0;
            // Top down: gravel over the step's floor dug first, not brought down into it (e446).
            foreach (BlockPos q in new[] { m.From.UpCopy(2), m.To.UpCopy(), m.To })
            {
                if (Free(q)) continue;
                if (!CutOk(q)) throw new TaskFail("could not cut a step up at " + P(q) + ": " + BlockName(q) + " (built, claimed, wet, or too hard for what I carry)");
                var outcome = new string[2];
                foreach (object s in DigBlock(q, outcome, null, false, BreakWhy.Way)) yield return s;
                if (!Free(q)) throw new TaskFail("could not dig the " + BlockName(q) + " at " + P(q) + " for a step up: " + (outcome[1] ?? outcome[0] ?? "it stays"));
                dug++;
            }
            foreach (object s in CenterOn(Center(m.To))) yield return s;
            if (bot.ServerPos.Y < m.To.Y - 0.2 || HorizDist(bot.ServerPos.XYZ, Center(m.To)) > 0.9)
                throw new TaskFail("cut a step up at " + P(m.To) + " but could not step onto it (at " + P(bot.ServerPos.XYZ) + ")");
            Progress("a step cut up into the slope at " + P(m.To) + " (" + dug + " block(s) dug); now at " + P(bot.ServerPos.XYZ));
        }

        /// <summary>The step under the feet dug out (it must be one a bot put), what fell picked up; the bot drops a block.</summary>
        IEnumerable<object> TakeStepUnderFeet(BlockPos under, bool[] ok)
        {
            StepBlock s0 = StepAt(under);
            if (s0 == null) yield break;
            HashSet<long> lying = LyingAround(Center(under), 3);
            var dug = new string[2];
            foreach (object s in DigBlock(under, dug, () => StepAt(under) == null ? "not a step a bot put" : null, true, BreakWhy.Own)) yield return s;
            Block now = sapi.World.BlockAccessor.GetBlock(under, BlockLayersAccess.Solid);
            if (now.Id != 0 && now.Replaceable < 6000)
            {
                if (dug[0] != null || dug[1] != null) Progress("the step at " + P(under) + " stays: " + (dug[1] ?? dug[0]));
                yield break;
            }
            StepTaken(under);
            yield return 0.5;                                          // the drop onto the next block
            var swept = new string[2];
            foreach (object s in SweepUp(lying, bot.ServerPos.XYZ, 3, swept)) yield return s;
            ok[0] = true;
        }

        /// <summary>
        /// A staircase one walks up, kept for everyone (a way wanted, or steps=keep): from the ledge back out over the low
        /// ground, one block higher a cell nearer the ledge, each column filled from the ground; built from below, climbed
        /// step by step as it grows. built[0] false (nothing put) when the ground there is not fit for it: a pillar then.
        /// </summary>
        IEnumerable<object> StairUp(StepMove m, bool[] built)
        {
            StairShape sh = StairFor(m);
            if (sh == null || StepBlocksCarried(false) < sh.Total) yield break;
            List<BlockPos> cols = sh.Cols;
            List<int> bases = sh.Bases;
            Progress("a staircase of " + (m.H - 1) + " steps (" + sh.Total + " blocks) up to " + P(m.To) + ", to stay");
            foreach (object s in StepToFoot(sh.Foot)) yield return s;
            for (int j = m.H - 1; j >= 1; j--)
            {
                BlockPos c = cols[j - 1];
                for (int y = bases[j - 1] + 1; y <= c.Y; y++)
                {
                    PlayAnim("interactstatic");
                    yield return 0.25;
                    StopAnim("interactstatic");
                    if (!PutStep(new BlockPos(c.X, y, c.Z, 0), false, true)) throw new TaskFail("could not put the step at " + P(new BlockPos(c.X, y, c.Z, 0)) + " (" + CarriedText() + ")");
                    built[0] = true;
                }
                foreach (object s in CenterOn(Center(c.UpCopy()))) yield return s;         // one wide: slowly, not past it
                if (bot.ServerPos.Y < c.Y + 0.6) throw new TaskFail("could not step up onto the stair at " + P(c.UpCopy()) + " (at " + P(bot.ServerPos.XYZ) + ")");
            }
            foreach (object s in WalkPlain(Center(m.To), 0.25)) yield return s;
            Progress("up a staircase of " + (m.H - 1) + " steps at " + P(m.From) + " (kept for everyone); now at " + P(bot.ServerPos.XYZ));
        }

        class StairShape
        {
            public readonly List<BlockPos> Cols = new List<BlockPos>();     // per step j=1..H-1: its column at the step's height
            public readonly List<int> Bases = new List<int>();               // the ground's height under each
            public int Total;                                                // blocks it takes
            public BlockPos Foot;                                            // the low ground the bottom step is climbed from
        }

        /// <summary>
        /// Where a staircase up to m.To goes (StairUp): from the ledge back out over the low ground, one block lower a cell
        /// farther, each column filled from the ground; null when the ground there will not take one (no room over a step, a
        /// roof, nothing firm and natural under it, a road, a claim, nowhere to stand at its foot).
        /// </summary>
        StairShape StairFor(StepMove m)
        {
            int dx = m.To.X - m.From.X, dz = m.To.Z - m.From.Z;
            int top = m.To.Y;                               // the ledge's feet level
            var sh = new StairShape();
            for (int j = 1; j <= m.H - 1; j++)
            {
                var c = new BlockPos(m.From.X - (j - 1) * dx, top - j - 1, m.From.Z - (j - 1) * dz, 0);
                // Room over the step (feet, head and one more to step up into) and firm natural ground under it.
                for (int k = 1; k <= 3; k++) if (!Free(c.UpCopy(k))) return null;
                if (!SkyOver(c.UpCopy(), false)) return null;
                // The ground under the step: the first solid cell down from the step's own (that cell itself: no fill).
                int g = c.Y;
                while (g > c.Y - 7 && Free(new BlockPos(c.X, g, c.Z, 0))) g--;
                var ground = new BlockPos(c.X, g, c.Z, 0);
                if (Free(ground) || !NaturalGround(ground) || RoadAt(ground)) return null;
                for (int y = g + 1; y <= c.Y; y++) if (!StepCellOk(new BlockPos(c.X, y, c.Z, 0))) return null;
                sh.Cols.Add(c);
                sh.Bases.Add(g);
                sh.Total += c.Y - g;
            }
            sh.Foot = new BlockPos(m.From.X - (m.H - 1) * dx, m.From.Y, m.From.Z - (m.H - 1) * dz, 0);
            return Standable(sh.Foot) ? sh : null;
        }

        /// <summary>
        /// Blocks to stand on, dug by hand from soft natural ground round about (soil first; gravel or sand only for a pillar):
        /// the top of the ground, under the open sky, nowhere near what someone built, in no claim, not the ground the steps go on.
        /// </summary>
        IEnumerable<object> DigStepBlocks(int need, int hanging, StepPlan plan, bool underground = false)
        {
            // underground: in a cave, for the way up a shaft (DeepPit.cs) — its soft floor and walls dug, no sky over them.
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var keepOff = new HashSet<long>();
            foreach (StepMove m in plan.Moves)
            {
                for (int dx = -1; dx <= 1; dx++)
                    for (int dz = -1; dz <= 1; dz++)
                        for (int dy = -2; dy <= 1; dy++)
                        {
                            keepOff.Add(Key(new BlockPos(m.From.X + dx, m.From.Y + dy, m.From.Z + dz, 0)));
                            keepOff.Add(Key(new BlockPos(m.To.X + dx, m.To.Y + dy, m.To.Z + dz, 0)));
                        }
            }
            // A few blocks are dug where it stands; more is a work of its own (`dig` where digging is fine), not a hole field here.
            if (!underground && need - StepBlocksCarried(false) > StepMaxUp) yield break;
            // What lies by its feet first.
            foreach (object s in PickUpStepBlocks(bot.ServerPos.XYZ, 4)) yield return s;
            // Deep under the ground (26.11 «Тест-100» e2): Гостомысл at the bottom of a ravine 15 under the land, 32 m from
            // Сосновый Лог's fire — granite walls, a pond floored with muddy gravel at his feet, a flint shovel: «found no more
            // soft ground here to dig» for an hour and a half. The village's ban on pits (SettlementCore) is for its ground,
            // not for the floor of a hole this deep under it; muddy gravel and peat are dug as a player digs them for a pillar;
            // a pond's floor is dug where the water over it is a block deep at most, waded to as a player wades, head above it.
            int land = underground ? LandLevel(BodyFeet()) : 0;
            int tries = 0;
            while (tries < need + 6 && (StepBlocksCarried(false) < need || StepBlocksCarried(true) < hanging))
            {
                tries++;
                bool wantHanging = StepBlocksCarried(true) < hanging;
                BlockPos feet = BodyFeet(), best = null;
                double bestD = double.MaxValue;
                int round = underground ? ShaftRound : 6;          // (under the ground: as far as the shaft's own search looks)
                for (int dx = -round; dx <= round; dx++)
                {
                    for (int dz = -round; dz <= round; dz++)
                    {
                        for (int dy = -3; dy <= 1; dy++)
                        {
                            // Not the ground it stands on nor right by it, and not a block over a hollow: dug, it opens a drop
                            // (18.10 e254 Олеся: «dug soil-low-normal at 504878 116 514913 for steps» — the block under her
                            // own feet, the nearest by the count; a cave under it, she fell 3 blocks into her own pit and no
                            // walk, climb or unstuck got her out).
                            if (Math.Abs(dx) <= 1 && Math.Abs(dz) <= 1) continue;
                            var p = new BlockPos(feet.X + dx, feet.Y + dy, feet.Z + dz, 0);
                            if (keepOff.Contains(Key(p))) continue;
                            if (Free(p.DownCopy())) continue;
                            Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                            string code = b?.Code?.Path ?? "";
                            bool soil = code.StartsWith("soil-") || code.StartsWith("forestfloor") || (underground && code.StartsWith("peat-"));
                            bool loose = code.StartsWith("gravel-") || code.StartsWith("sand-") || (underground && code.StartsWith("muddygravel"));
                            if (!(soil || (!wantHanging && loose))) continue;
                            if (!Free(p.UpCopy()) || (!underground && !SkyOver(p.UpCopy(), false)) || StepAt(p) != null || WorkBlocked(p, null) != null) continue;
                            bool deep = underground && p.Y <= land - ShaftDeep;
                            if (underground && (Falls(ba.GetBlock(p.UpCopy(), BlockLayersAccess.Solid)) || !CutOk(p, false, 2, deep))) continue;
                            // (wet: water a block deep over it at most — waded to with the head out of it, not dived for)
                            if (deep && ba.GetBlock(p.UpCopy(2), BlockLayersAccess.Fluid).Id != 0) continue;
                            if (ba.GetBlockEntity(p) != null || BuiltNear(p) || (!deep && SettlementCore(p))) continue;
                            double d = dx * dx + dz * dz + dy * dy * 2;
                            if (d < bestD)
                            {
                                bestD = d;
                                best = p;
                            }
                        }
                    }
                }
                if (best == null) yield break;
                keepOff.Add(Key(best));
                if (!CanHit(best))
                {
                    string fail = null;
                    IEnumerator<object> walk = WalkTo(Center(best.UpCopy()), 1.8).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            fail = f.Message;
                            break;
                        }
                        yield return walk.Current;
                    }
                    if (fail != null) continue;
                }
                string what = ba.GetBlock(best, BlockLayersAccess.Solid).Code.ToShortString();
                var dug = new string[2];
                foreach (object s in DigBlock(best, dug, null, false, BreakWhy.Way)) yield return s;
                Block now = ba.GetBlock(best, BlockLayersAccess.Solid);
                if (now.Id != 0 && now.Replaceable < 6000) continue;
                yield return 0.4;
                foreach (object s in PickUpStepBlocks(Center(best), 3)) yield return s;
                Progress("dug " + what + " at " + P(best) + " for steps: " + StepBlocksCarried(false) + " of " + need);
            }
        }

        /// <summary>
        /// Blocks to stand on lying round about picked up (one just dug may have joined a heap lying there: the game merges
        /// items that lie together), whatever else lies there left lying.
        /// </summary>
        IEnumerable<object> PickUpStepBlocks(Vec3d around, int r)
        {
            var others = new HashSet<long>();
            foreach (EntityItem ei in GroundItems(around, r, st => !IsStepItem(st, false))) others.Add(ei.EntityId);
            var swept = new string[2];
            foreach (object s in SweepUp(others, around, r, swept)) yield return s;
        }

        const int CoreR = 40;               // macros.CORE: no ground dug this close to a village's centre or the base's spot
        double coreRead = -1e9;
        readonly List<int[]> coreCentres = new List<int[]>(), coreQuarries = new List<int[]>();

        /// <summary>
        /// The middle of a place where people live: within 40 m of a village's centre or the base's spot (village.json), not
        /// on its quarry plot — no ground dug there for steps (19.10 e329: «боты вскапывают землю прямо под ногами
        /// в деревне, от чего появляются ямы»: 65 blocks dug «for steps» round the fire of Смоляной Бор, 18–19.10). The same
        /// rule as the routine's for any ground (macros.ground_rule).
        /// </summary>
        bool SettlementCore(BlockPos p)
        {
            if (Seconds - coreRead > 60)
            {
                coreRead = Seconds;
                coreCentres.Clear();
                coreQuarries.Clear();
                try
                {
                    string path = Path.Combine(GamePaths.DataPath, "claudebots", "village.json");
                    if (File.Exists(path))
                    {
                        JObject v = JObject.Parse(File.ReadAllText(path));
                        if (v["baseSpot"] is JArray bs && bs.Count >= 3) coreCentres.Add(new[] { (int)bs[0], (int)bs[2] });
                        var boards = new List<JObject> { v };
                        if (v["villages"] is JArray vs)
                            foreach (JToken t in vs)
                                if (t is JObject vo)
                                {
                                    boards.Add(vo);
                                    if (vo["center"] is JArray c && c.Count >= 2) coreCentres.Add(new[] { (int)c[0], (int)c[c.Count - 1] });
                                }
                        foreach (JObject b in boards)
                            if (b["plots"] is JArray plots)
                                foreach (JToken pt in plots)
                                {
                                    string purpose = ((string)pt["purpose"] ?? "").ToLowerInvariant();
                                    if ((purpose.Contains("карьер") || purpose.Contains("quarry")) && pt["area"] is JArray a && a.Count == 4)
                                        coreQuarries.Add(new[] { (int)a[0], (int)a[1], (int)a[2], (int)a[3] });
                                }
                    }
                }
                catch (Exception e)
                {
                    sapi.Logger.Warning("[ClaudeBot] village.json for steps: " + e.Message);
                }
            }
            foreach (int[] q in coreQuarries)
                if (p.X >= q[0] && p.X <= q[2] && p.Z >= q[1] && p.Z <= q[3]) return false;
            foreach (int[] c in coreCentres)
                if (Sq(p.X - c[0]) + Sq(p.Z - c[1]) < CoreR * CoreR) return true;
            return false;
        }

        /// <summary>Something built within r blocks round (2; not natural ground, plants, trees or snow): a house, a fence, a road.</summary>
        bool BuiltNear(BlockPos p, int r = 2)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                    for (int dy = -1; dy <= 2; dy++)
                    {
                        var q = new BlockPos(p.X + dx, p.Y + dy, p.Z + dz, 0);
                        Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                        if (b == null || b.Id == 0 || b.Code == null) continue;
                        if (b.BlockMaterial == EnumBlockMaterial.Plant || b.BlockMaterial == EnumBlockMaterial.Leaves || b.BlockMaterial == EnumBlockMaterial.Snow || IsTreeLog(b)) continue;
                        if (NaturalGround(q) && !RoadAt(q)) continue;
                        string c = b.Code.Path;
                        if (c.StartsWith("loose") || c.StartsWith("tallgrass") || c.StartsWith("flower") || c.StartsWith("fern")) continue;
                        // What a cave grows by itself — stalactites, crystals, saltpeter on its walls — is no one's building
                        // (21.10 e432: Клод's staircase down to Ледовая stopped at 91 over stalagsection-peridotite, «something
                        // built by it» on every side).
                        if (c.StartsWith("stalagsection") || c.StartsWith("crystal") || c.StartsWith("saltpeter") || c.StartsWith("meteorite")
                            || c.StartsWith("regolith")) continue;
                        return true;
                    }
            return false;
        }

        // ---- the order: steps [clean|keep|list] [r=] ----

        /// <summary>
        /// steps: the steps this bot put round about (r=24): temporary and kept. steps clean: its temporary ones dug out and back
        /// into the bag (top down, from beside them). steps keep: its temporary ones left for everyone (a way that is wanted).
        /// </summary>
        IEnumerable<object> StepsSkill(JObject o)
        {
            StepsLoad();
            string what = ((string)o["what"] ?? (string)o["text"] ?? (string)o["action"] ?? "list").Trim().ToLowerInvariant();
            double r = (double?)o["r"] ?? 24;
            Vec3d me = bot.ServerPos.XYZ;
            var mine = new List<StepBlock>();
            foreach (StepBlock s in stepBlocks.ToArray())
            {
                if (s.Bot != (def?.Id ?? 0)) continue;
                var p = new BlockPos(s.X, s.Y, s.Z, 0);
                if (Math.Sqrt(Sq(s.X + 0.5 - me.X) + Sq(s.Z + 0.5 - me.Z)) > r || StepAt(p) == null) continue;
                mine.Add(s);
            }
            if (what == "keep")
            {
                int n = 0;
                foreach (StepBlock s in mine) if (!s.Keep) { s.Keep = true; n++; }
                StepsSave();
                job.Status = n + " step block(s) of mine within " + N(r) + " m left for everyone";
                yield break;
            }
            if (what == "clean" || what == "take" || what == "remove")
            {
                mine.RemoveAll(s => s.Keep);
                // Highest first: a pillar comes down from its top, as a player takes a pillar apart.
                mine.Sort((a, b) => b.Y.CompareTo(a.Y));
                int taken = 0;
                var left = new List<string>();
                HashSet<long> lying = LyingAround(me, (int)r + 4);
                foreach (StepBlock s in mine)
                {
                    var p = new BlockPos(s.X, s.Y, s.Z, 0);
                    if (StepAt(p) == null) continue;
                    var dug = new string[2];
                    foreach (object st in DigBlock(p, dug, () => StepAt(p) == null ? "not a step a bot put" : null, false, BreakWhy.Own)) yield return st;
                    Block now = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
                    if (now.Id == 0 || now.Replaceable >= 6000)
                    {
                        StepTaken(p);
                        taken++;
                    }
                    else left.Add(P(p) + ": " + (dug[1] ?? dug[0] ?? "stays"));
                    if (dug[1] != null) break;
                }
                yield return 0.6;
                var swept = new string[2];
                foreach (object st in SweepUp(lying, bot.ServerPos.XYZ, 6, swept)) yield return st;
                job.Status = "took back " + taken + " step block(s) of mine" + (left.Count > 0 ? "; left: " + Clip(string.Join("; ", left.ToArray()), 300) : "")
                    + "; in the bag now " + StepBlocksCarried(false) + " block(s) to stand on";
                yield break;
            }
            var lines = new List<string>();
            foreach (StepBlock s in mine) lines.Add(s.X + " " + s.Y + " " + s.Z + " " + s.Code + (s.Keep ? " (kept)" : ""));
            job.Status = mine.Count == 0 ? "no steps of mine within " + N(r) + " m; blocks to stand on in my bag: " + StepBlocksCarried(false)
                : mine.Count + " step block(s) of mine within " + N(r) + " m: " + Clip(string.Join("; ", lines.ToArray()), 600) + "; in my bag " + StepBlocksCarried(false) + " more";
            yield return null;
        }
    }
}
