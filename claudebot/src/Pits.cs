using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Out of a hole as a player gets out of one (12.10: «если непись застрял и не может выбраться из мягких
    /// сыпучих блоков, он должен самостоятельно, даже без лопаты, выбраться»). On the road to the smithy the bots dug holes
    /// two deep in gravel, stood in them, and the gravel round about slid in after them (it falls sideways into any cell
    /// with air under it): Ждана walked into the walls for minutes, then a player dug her out.
    ///
    /// When a walk cannot start or stalls and the bot is down in the ground with nothing over it but sky or a tree's crown
    /// (natural ground at head height on two sides or more), or soft ground fills its own cells: that ground dug out by
    /// hand, the head's first; then a block from the bag under its feet with a hop, as a player pillars up (soil, packed
    /// earth, gravel, sand — the hole gets filled too); with none in the bag, a soft block of the hole's wall at head height
    /// dug by hand, the side it is going first — the block for the next hop. Never under a roof, in a cellar, a tunnel or a
    /// mine; never into a claim it may not dig or build in.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>Natural ground a bare hand digs: gravel, sand, soil, forest floor, a snow block — not rock, roads or fields.</summary>
        static bool SoftGround(Block b)
        {
            if (b == null || b.Id == 0 || b.Code == null) return false;
            string p = b.Code.Path;
            return p.StartsWith("gravel-") || p.StartsWith("sand-") || p.StartsWith("soil-") || p.StartsWith("forestfloor")
                || p.StartsWith("muddygravel") || p.StartsWith("snowblock");
        }

        /// <summary>The ground a hole is dug in: soft ground, rock, and the paths laid on it.</summary>
        static bool HoleWall(Block b)
        {
            if (SoftGround(b)) return true;
            string p = b?.Code?.Path ?? "";
            return p.StartsWith("rock-") || p.StartsWith("crackedrock-") || p.StartsWith("ore-") || p.StartsWith("packeddirt")
                || p.StartsWith("stonepath");
        }

        /// <summary>What goes under the feet to climb out, cheapest first (blocks, from the hands or the bag); then any block
        /// the steps stand on (Steps.cs StepSlot: cobblestone, rock, stone path, logs).</summary>
        static readonly string[] FillKinds = { "soil-", "gravel-", "sand-", "packeddirt" };

        /// <summary>The cell the bot's feet are in, as they are (not lifted onto what is in it).</summary>
        BlockPos BodyFeet() => new BlockPos((int)Math.Floor(bot.ServerPos.X), (int)Math.Floor(bot.ServerPos.Y + 0.01), (int)Math.Floor(bot.ServerPos.Z), 0);

        /// <summary>Soft ground in the body's own cells (it slid in on the bot), the head's first; null when there is none.</summary>
        BlockPos GroundInBody(BlockPos feet)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockPos c in new[] { feet.UpCopy(), feet })
            {
                if (!Free(c) && SoftGround(ba.GetBlock(c, BlockLayersAccess.Solid))) return c;
            }
            return null;
        }

        /// <summary>
        /// Nothing over the head but sky, a tree's crown or plants (some 8 blocks up): not a house, a cellar, a tunnel or a
        /// mine. Buried, the soft ground piled straight over the head counts as open: it is dug out or falls.
        /// </summary>
        bool SkyOver(BlockPos feet, bool buried)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int dy = buried ? 0 : 2;
            if (buried)
            {
                while (dy <= 8 && SoftGround(ba.GetBlock(feet.UpCopy(dy), BlockLayersAccess.Solid))) dy++;
                dy = Math.Max(dy, 2);
            }
            for (int top = dy + 8; dy <= top; dy++)
            {
                Block b = ba.GetBlock(feet.UpCopy(dy), BlockLayersAccess.Solid);
                if (b == null || b.Id == 0 || b.BlockMaterial == EnumBlockMaterial.Leaves || b.BlockMaterial == EnumBlockMaterial.Plant || IsTreeLog(b)) continue;
                return false;
            }
            return true;
        }

        /// <summary>Sides of the feet cell walled at head height by the ground (natural ground, not a wall someone built).</summary>
        int WallsRound(BlockPos feet)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int n = 0;
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                BlockPos head = feet.AddCopy(f).Up();
                if (!Free(head) && HoleWall(ba.GetBlock(head, BlockLayersAccess.Solid))) n++;
            }
            return n;
        }

        /// <summary>
        /// No way out on foot: every place a walker gets to from here (a step up or down, a drop of up to three; some 96
        /// cells within 8 blocks) is walled in by the ground as well. A mine's stairs or a gully lead out: not trapped.
        /// A room under a roof is no way out, its walls built or not (07.11 «Брод» №53: Забава at the bottom of an old kiln's
        /// pit, two deep, its one side open down into the cellar beside it — the cellar's brick walls made it «open», and
        /// neither a walk, ClimbOut nor unstuck took her up; the pit's sides she dug with her shovel, and got lower). Two up
        /// over the feet, or a ladder: a way out.
        /// </summary>
        bool Trapped(BlockPos feet)
        {
            var seen = new HashSet<long> { Key(feet) };
            var queue = new Queue<BlockPos>();
            queue.Enqueue(feet);
            while (queue.Count > 0)
            {
                BlockPos c = queue.Dequeue();
                if (IsLadder(c) || IsLadder(c.UpCopy())) return false;
                if (c != feet && (c.Y >= feet.Y + 2 || WallsRound(c) < 2 && SkyOver(c, false))) return false;
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f), to = null;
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
                    if (to == null || Math.Abs(to.X - feet.X) > 8 || Math.Abs(to.Z - feet.Z) > 8 || !seen.Add(Key(to))) continue;
                    if (seen.Count > 96) return false;              // a wide place: not a hole
                    queue.Enqueue(to);
                }
            }
            return true;
        }

        /// <summary>Down in a hole under the open sky with no way out on foot, or buried in soft ground: what ClimbOut is for.</summary>
        bool InHole()
        {
            if (bot == null || !bot.Alive || bot.MountedOn != null || InDeepWater()) return false;
            BlockPos feet = BodyFeet();
            if (GroundInBody(feet) != null) return SkyOver(feet, true);
            if (InPitTrap(feet)) return true;          // down in a pit trap (Livestock.cs): out as from any hole
            if (WallsRound(feet) >= 2 && SkyOver(feet, false) && Trapped(feet)) return true;
            return !SkyOver(feet, false) && HoleBeside(feet) != null;
        }

        /// <summary>
        /// Under a roof at the bottom of a hole open to the sky a step off: that hole's cell (null: none). Брод №53: Забава
        /// stood in the cellar's doorway (512125 114 513832, soil over her head), the pit she came down into a cell north —
        /// a player steps back into the pit and climbs out there.
        /// </summary>
        BlockPos HoleBeside(BlockPos feet)
        {
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                BlockPos n = feet.AddCopy(f);
                if (Standable(n) && SkyOver(n, false) && WallsRound(n) >= 2 && Trapped(n)) return n;
            }
            return null;
        }

        // ---- a hollow with no way out (26.10 Железный Брод) ----
        // A natural sinkhole 35 m from the village's hearth, 512148–512162 × 513880–513892: from the land at 116 down to 88,
        // its walls rock (claystone) under four of soil. Ратмир's hop to the pond came on its bottom and the steps took him
        // down by jumps; Забава, sent to give him a few things there, walked after him down two drops the game's search takes
        // (three and four) and fell off the second ledge eight more. Neither got out: no blocks to stand on, rock to bare hands.

        const int HollowReach = 16, HollowCells = 600, HollowRing = 10;
        const double HollowThrow = 10;      // from the rim a thing is thrown down to someone this far off (give)

        /// <summary>The level of the land round a place: the middle height of the ground (a walker's feet from the sky down) on
        /// a ring HollowRing out — a point of it over the hollow itself, a pond or a ravine does not pull it down — or NoFeet.</summary>
        int LandRound(BlockPos at)
        {
            var ys = new List<int>();
            for (int i = 0; i < 16; i++)
            {
                double a = i * Math.PI / 8;
                int y = ColumnFeet((int)Math.Floor(at.X + 0.5 + HollowRing * Math.Cos(a)), (int)Math.Floor(at.Z + 0.5 + HollowRing * Math.Sin(a)));
                if (y != NoFeet) ys.Add(y);
            }
            if (ys.Count < 8) return NoFeet;
            ys.Sort();
            return ys[ys.Count / 2];
        }

        class Hollow
        {
            public readonly HashSet<long> Cells = new HashSet<long>();
            public int Up = int.MaxValue;           // how far up over its floor the lowest way out is
            public BlockPos Floor, Exit;            // where one climbs out, and the land one steps onto
            public bool Rock;                       // the wall there is not soft ground: bare hands do not dig it
        }

        /// <summary>
        /// The hollow under the open sky a walker does not get out of, the cell in it (null when it is none, or not loaded):
        /// none of the places a walker gets to from there (level, a step up of one with room over the head, down up to four
        /// as the game's search drops) stands within a block of level (the level to get back up to), none is HollowReach
        /// off, and there are at most HollowCells of them. With its lowest way out over its walls.
        /// </summary>
        Hollow ShutHollow(BlockPos cell, int level)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (level == NoFeet || cell.Y >= level - 3 || ba.GetChunkAtBlockPos(cell) == null || !Standable(cell) || !SkyOver(cell, false)) return null;
            var h = new Hollow();
            h.Cells.Add(Key(cell));
            var queue = new Queue<BlockPos>();
            var cells = new List<BlockPos> { cell };
            queue.Enqueue(cell);
            while (queue.Count > 0)
            {
                BlockPos c = queue.Dequeue();
                if (ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) return null;     // water in it: one swims, not judged here
                if (IsLadder(c) || IsLadder(c.UpCopy())) return null;                // a ladder out (a shaft's, one set there)
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f), to = null;
                    if (ba.GetChunkAtBlockPos(n) == null) return null;
                    if (IsLadder(n) || IsLadder(n.UpCopy())) return null;
                    if (Standable(n)) to = n;
                    else if (Standable(n.UpCopy()) && Free(c.UpCopy(2))) to = n.UpCopy();
                    else if (Free(n) && Free(n.UpCopy()))
                    {
                        for (int k = 1; k <= 4 && to == null; k++)
                        {
                            BlockPos d = n.DownCopy(k);
                            if (Standable(d)) to = d;
                            else if (!Free(d)) break;
                        }
                    }
                    if (to == null || !h.Cells.Add(Key(to))) continue;
                    if (to.Y >= level - 1 || Math.Abs(to.X - cell.X) > HollowReach || Math.Abs(to.Z - cell.Z) > HollowReach
                        || h.Cells.Count > HollowCells) return null;
                    queue.Enqueue(to);
                    cells.Add(to);
                }
            }
            // The lowest way out: a place to stand on the land beside the hollow (not a ledge in it), with room up the hollow's
            // own column to it.
            foreach (BlockPos c in cells)
            {
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = c.AddCopy(f);
                    for (int y = c.Y + 2; y <= c.Y + 40 && y - c.Y < h.Up; y++)
                    {
                        if (!Free(new BlockPos(c.X, y + 1, c.Z, 0))) break;            // the column over it shut: no pillar up there
                        var top = new BlockPos(n.X, y, n.Z, 0);
                        if (y < level - 1 || !Standable(top) || h.Cells.Contains(Key(top))) continue;
                        bool rock = false;
                        for (int w = c.Y + 1; w < y && !rock; w++)
                        {
                            Block b = ba.GetBlock(new BlockPos(n.X, w, n.Z, 0), BlockLayersAccess.Solid);
                            if (b != null && b.Id != 0 && !SoftGround(b)) rock = true;
                        }
                        h.Up = y - c.Y;
                        h.Floor = c;
                        h.Exit = top;
                        h.Rock = rock;
                        break;
                    }
                }
            }
            return h;
        }

        /// <summary>The hollow the bot stands in (ShutHollow from its feet, the land round it the level), or null.</summary>
        Hollow HollowHere()
        {
            if (bot == null || !bot.Alive || bot.MountedOn != null || InDeepWater()) return null;
            BlockPos feet = StepStart() ?? BodyFeet();
            return ShutHollow(feet, LandRound(feet));
        }

        /// <summary>
        /// What getting out of a hollow takes, in words: the lowest way out, its wall, the blocks for a pillar (and those
        /// carried), ladders, a pickaxe; and that someone up on the rim can throw blocks down (give).
        /// </summary>
        string HollowNeeds(Hollow h)
        {
            if (h == null || h.Exit == null) return "";
            int pillar = Math.Max(1, h.Up - 1), have = StepBlocksCarried(false);
            return "down in a hollow with no way out on foot: the lowest way out is " + h.Up + " block(s) up at " + P(h.Exit) + " from "
                + P(h.Floor) + ", its wall " + (h.Rock ? "rock (bare hands and a shovel do not dig it; a pickaxe cuts steps up it)" : "soft ground (dug by hand)")
                + "; a pillar of " + pillar + " block(s) gets me out (soil, gravel, sand, cobblestone, logs — I have " + have + ")"
                + ", or " + pillar + " ladder(s) on the wall (7 sticks make 3)"
                + "; someone up on the rim can throw the blocks down to me (give player=<me> list=soil:" + Math.Max(1, pillar - have) + ")";
        }

        double hollowRefusedAt = -1e9;      // the walk last refused to go down into a hollow (GiveSkill throws down from the rim then)
        BlockPos hollowRim;                 // and the land at its lowest way out, where one stands over it

        /// <summary>
        /// A walk's goal at the bottom of a hollow it would not come out of (ShutHollow, the bot's own level the level), the bot
        /// not in it already and short of the blocks to pillar out again: the walk does not go — the words why; else null.
        /// A player does not jump into a sinkhole he cannot climb out of, even to hand a friend something.
        /// </summary>
        string IntoHollow(Vec3d target)
        {
            if (bot == null || HorizDist(bot.ServerPos.XYZ, target) > 48 || target.Y > bot.ServerPos.Y - 3.5) return null;
            var cell = new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z), 0);
            if (sapi.World.BlockAccessor.GetChunkAtBlockPos(cell) == null) return null;
            if (!Standable(cell))
            {
                BlockPos by = StandNear(cell.X, cell.Y, cell.Z, 2, false);
                if (by == null) return null;
                cell = by;
            }
            BlockPos feet = StepStart() ?? BodyFeet();
            int level = feet.Y, land = LandRound(cell);
            if (land != NoFeet) level = Math.Min(level, land);
            Hollow h = ShutHollow(cell, level);
            if (h == null || h.Exit == null) return null;
            if (h.Cells.Contains(Key(feet)) || h.Cells.Contains(Key(feet.DownCopy())) || h.Cells.Contains(Key(feet.UpCopy()))) return null;
            if (StepBlocksCarried(false) >= h.Up - 1) return null;          // blocks to pillar out again: as a player would go down
            hollowRefusedAt = Seconds;
            hollowRim = h.Exit;
            return "not going down to " + P(target) + ": it is at the bottom of a hollow " + (int)Math.Round(feet.Y - target.Y)
                + " below me with no way out on foot — the lowest way out is " + (h.Up) + " block(s) up at " + P(h.Exit)
                + (h.Rock ? " over rock" : "") + "; down there I would be shut in too. With " + (h.Up - 1) + " block(s) to stand on (I have "
                + StepBlocksCarried(false) + ") I would climb out again; or go round it";
        }

        int pocketWalks;                    // walks out of a pocket under way (WalkTo): the walk anew from there gets one more

        /// <summary>
        /// Not a step from here under the open sky that the way over the land takes (Routes.cs ColumnFeet: the same level,
        /// a block up, up to three down, onto ground — not onto boughs or a trunk) and the walk makes: perched on a pine's
        /// boughs by a cliff, in a notch of a slope. 19.10 20:50 e391: Вышата on the boughs at 504664 125 515033 — gravel
        /// two high east and south, a drop of eight west, more boughs north; InHole had him free (the boughs bear a walker),
        /// the pathfinder and the land saw no way («1 places looked over»), and all eight hops of a travel failed in five
        /// seconds, till the overseer's unstuck put a block under his feet and dug a step. A step up counts when the walk
        /// takes it: the search finds it, and the cell two over the feet is free (Paths.cs StepUnderCeiling — the walk's own
        /// rule: on the block he put under his feet at 126 the bough at 128 stopped the hop up, though the search saw a way).
        /// </summary>
        bool Pocketed()
        {
            if (bot == null || !bot.Alive || bot.MountedOn != null || InDeepWater()) return false;
            BlockPos feet = BodyFeet();
            if (IsLadder(feet) || IsLadder(feet.DownCopy()) || !SkyOver(feet, false)) return false;
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                BlockPos n = feet.AddCopy(f);
                if (sapi.World.BlockAccessor.GetChunkAtBlockPos(n) == null) return false;     // not loaded: no telling
                int y = ColumnFeet(n.X, n.Z, feet.Y);
                if (y == NoFeet) continue;
                if (y <= feet.Y) return false;
                if (Free(feet.UpCopy(2)) && PathExists(bot.ServerPos.XYZ, new Vec3d(n.X + 0.5, y, n.Z + 0.5), 0, 300)) return false;
            }
            return true;
        }

        /// <summary>
        /// For a walk with no way (Skills.cs WalkTo): out of the pocket, when it is in one, then the walk anew from there;
        /// walked[0] true when it got out (the walk anew is done then, or has failed). Twice deep at most: the walk anew may
        /// get out of one more, not of one after another.
        /// </summary>
        IEnumerable<object> WalkOutOfPocket(Vec3d target, double near, double timeout, bool[] walked)
        {
            if (pocketWalks >= 2 || !Pocketed()) yield break;
            pocketWalks++;
            try
            {
                foreach (object s in OutOfPocket(target, walked)) yield return s;
                if (!walked[0] || bot.ServerPos.DistanceTo(target) <= near) yield break;
                foreach (object s in WalkTo(target, near, timeout)) yield return s;
            }
            finally
            {
                pocketWalks = Math.Max(0, pocketWalks - 1);      // (never below zero: a job's end may have reset it, 15.11 review)
            }
        }

        /// <summary>
        /// Out of a pocket (Pocketed) as a player gets off a bough by a cliff: up as out of a shaft (ClimbOut: a block from the
        /// bag or the wall's soft ground under the feet, up to the ground round about), then a stair cut up — or on along the
        /// level — into the ground beside, a step at a time, till there is a step the walk takes (Stuck.cs DigStairsOut);
        /// three at most. moved[0]: it got anywhere.
        /// </summary>
        IEnumerable<object> OutOfPocket(Vec3d toward, bool[] moved)
        {
            Vec3d from = bot.ServerPos.XYZ.Clone();
            Progress("no step over the land from " + P(BodyFeet()) + " (boughs, a ledge or a notch): getting out of there first");
            var did = new int[2];
            foreach (object s in ClimbOut(toward, did, true)) yield return s;
            int steps = 0;
            for (int i = 0; i < 3 && Pocketed(); i++)
            {
                var dug = new int[2];
                foreach (object s in DigStairsOut(toward, dug, 1, true)) yield return s;
                if (dug[0] == 0) break;
                steps += dug[0];
            }
            moved[0] = bot.ServerPos.XYZ.DistanceTo(from) >= 0.5;
            if (!moved[0]) yield break;
            landFails.Clear();          // the land looked over from the pocket: anew from here
            string line = "out of the pocket at " + P(from) + ": " + did[0] + " block(s) under my feet, " + steps + " step(s) dug; now at "
                + P(BodyFeet()) + (Pocketed() ? " (still no step from here)" : "");
            Progress(line);
            Log(line);
        }

        ItemSlot FillSlot()
        {
            var slots = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            foreach (string k in FillKinds)
            {
                foreach (ItemSlot s in slots)
                {
                    if (s == null || s.Empty || s.Itemstack.Block == null) continue;
                    if (s.Itemstack.Collectible.Code.Path.StartsWith(k)) return s;
                }
            }
            // 26.10: the steps planned «a pillar of 6 … soil, gravel, sand, cobblestone, rock, stone path, logs», the climb out
            // put only the first three under the feet — logs and cobblestone in the bag were no way up.
            return StepSlot(false);
        }

        /// <summary>
        /// Out of the hole (see the class): did[0] blocks put under the feet, did[1] dug by hand. Stops when it is out (not
        /// down in a hole any more), when nothing more can be done, or after 8 steps.
        /// </summary>
        IEnumerable<object> ClimbOut(Vec3d toward, int[] did, bool shaft = false)
        {
            // shaft: up the open shaft over a wide place below (a cave the bot fell into through the roof it dug, 18.10 e254
            // Олеся at 504878 113 514913): no way out on foot found, so up as from a hole, wide as the place is.
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d from = bot.ServerPos.XYZ.Clone();
            string stop = null;
            bool dugWall = false, laddered = false;
            bot.wppathTraverser.Stop();
            for (int round = 0; round < (shaft ? 16 : 8) && bot != null && bot.Alive; round++)
            {
                BlockPos feet = BodyFeet();
                // Buried: the ground in its own cells out first, the head's first.
                BlockPos inBody = GroundInBody(feet);
                if (inBody != null)
                {
                    // (a bot's step put in the body's cell — someone's pillar, e11 — is dug out under any roof: nothing falls)
                    if (!SkyOver(feet, true) && StepAt(inBody) == null)
                    {
                        stop = "buried under a roof";
                        break;
                    }
                    var ok = new bool[1];
                    foreach (object s in DigByHand(inBody, ok)) yield return s;
                    if (!ok[0])
                    {
                        stop = "could not dig out the " + ba.GetBlock(inBody, BlockLayersAccess.Solid).Code.ToShortString() + " at " + P(inBody);
                        break;
                    }
                    did[1]++;
                    continue;
                }
                // Under a roof by the hole (a cellar's doorway at its bottom, Брод №53): back into the hole's cell, out from there.
                if (!shaft && !InPitTrap(feet) && !SkyOver(feet, false))
                {
                    BlockPos open = HoleBeside(feet);
                    if (open != null)
                    {
                        var stepped = new bool[1];
                        foreach (object s in StepTo(Center(open), 0.3, 4, stepped)) yield return s;
                        if (!stepped[0] || !BodyFeet().Equals(open))
                        {
                            stop = "could not step back into the hole at " + P(open) + " from under the roof";
                            break;
                        }
                        feet = BodyFeet();
                    }
                }
                // Out, or a way out on foot — but a block just dug out of the wall goes under the feet all the same: the hole
                // gets shallower, not one more hole beside it.
                if (shaft)
                {
                    // Up the shaft till the feet are level with the ground round its top (a cave's sides open at head height
                    // are no way out: e254).
                    int rim = ShaftRim(feet);
                    if (!SkyOver(feet, false) || rim == int.MinValue || feet.Y >= rim) break;
                }
                else if (!InPitTrap(feet) && (WallsRound(feet) < 2 || !SkyOver(feet, false) || (!dugWall && !Trapped(feet)))) break;
                bool justDug = dugWall;
                dugWall = false;
                // A block under the feet with a hop, as a player pillars up.
                // In a pit trap on its trough or hen box: onto a free cell of its floor first, the block goes there.
                bool inTrap = InPitTrap(feet);
                if (inTrap) foreach (object s in OffPitFurniture(feet)) yield return s;
                if (inTrap) feet = BodyFeet();
                ItemSlot slot = Free(feet.UpCopy(2)) && WorkBlocked(feet, null) == null ? FillSlot() : null;
                if (slot != null)
                {
                    var ok = new bool[1];
                    foreach (object s in PillarUp(feet, slot, ok)) yield return s;
                    if (ok[0])
                    {
                        did[0]++;
                        continue;
                    }
                }
                if (justDug) break;            // the block dug did not go under the feet (no room over the head): the step it left will do
                // A ladder of sticks from the bag against the wall, and up it (12.10 Гордей made 21 and stood in the pit with
                // them); it stays there, a way in and out for everyone (the walks find ladders themselves).
                if (slot == null && (CountCarried(IsLadderItem) > 0 || CountCarried(IsStick) >= 7))
                {
                    var up = new bool[1];
                    foreach (object s in LadderOut(feet, toward, up)) yield return s;
                    if (up[0])
                    {
                        did[0]++;
                        laddered = true;
                        continue;
                    }
                }
                // Nothing to put there: a soft block of the wall at head height, towards where it goes first.
                // Never the wall of a pit trap (03.11 stand: a block dug out of it was the animals' way out).
                BlockPos wall = inTrap ? null : SoftWall(feet, toward, shaft ? 3 : 1);
                if (wall == null)
                {
                    stop = slot == null ? "nothing in my bag to climb out on, and no soft ground in the walls to dig by hand" : "no room to climb";
                    break;
                }
                var dug = new bool[1];
                foreach (object s in DigByHand(wall, dug)) yield return s;
                if (!dug[0])
                {
                    stop = "could not dig the " + ba.GetBlock(wall, BlockLayersAccess.Solid).Code.ToShortString() + " at " + P(wall);
                    break;
                }
                did[1]++;
                dugWall = true;
            }
            if (did[0] + did[1] > 0)
            {
                int under = did[0] - (laddered ? 1 : 0);
                string line = "out of a hole at " + P(from) + ": " + (laddered ? "up a ladder of sticks I set there" + (under > 0 || did[1] > 0 ? ", " : "") : "")
                    + (under > 0 ? under + " block(s) put under my feet" : "")
                    + (under > 0 && did[1] > 0 ? ", " : "") + (did[1] > 0 ? did[1] + " dug by hand" : "") + (stop != null ? "; then: " + stop : "");
                Progress(line);
                Log(line);
            }
            else if (stop != null) Progress("down in a hole at " + P(from) + ": " + stop);
            // Out of a pit trap on blocks of its own: onto the rim and those blocks dug back from there — a step left in it is
            // the animals' way out (Livestock.cs).
            BlockPos was = new BlockPos((int)Math.Floor(from.X), (int)Math.Floor(from.Y + 0.01), (int)Math.Floor(from.Z), 0);
            if (did[0] > 0 && InPitTrap(was)) foreach (object s in PitStepsBack(was)) yield return s;
        }

        /// <summary>The lowest ground over the feet round the shaft's top (the feet's y one stands at on the four sides, from
        /// the sky down; Routes.cs ColumnFeet), at most 8 up; int.MinValue: none.</summary>
        int ShaftRim(BlockPos feet)
        {
            int rim = int.MaxValue;
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                int y = ColumnFeet(feet.X + f.Normali.X, feet.Z + f.Normali.Z);
                if (y != NoFeet && y > feet.Y && y - feet.Y <= 8) rim = Math.Min(rim, y);
            }
            return rim == int.MaxValue ? int.MinValue : rim;
        }

        /// <summary>
        /// An open door or gate within 2 blocks of the bot (a block up or down) with nobody in its doorway, the nearest; null
        /// if none. Caught by one, the walk shuts it and goes through as through any shut door (WalkPlain): an open leaf of
        /// a 1.22 door stands out along the wall, and Аве in the mini-barn slid along the wall into it again and again
        /// (12.10).
        /// </summary>
        BlockPos OpenDoorNear()
        {
            BlockPos feet = BodyFeet(), best = null;
            double bestD = double.MaxValue;
            for (int dx = -2; dx <= 2; dx++)
            {
                for (int dz = -2; dz <= 2; dz++)
                {
                    for (int dy = -1; dy <= 1; dy++)
                    {
                        var p = new BlockPos(feet.X + dx, feet.Y + dy, feet.Z + dz, 0);
                        bool open;
                        if (!IsDoor(p, out open) || !open || AnyoneIn(p) || AnyoneIn(p.UpCopy()) || DoorForbidden(p, false)) continue;
                        double d = dx * dx + dz * dz + dy * dy;
                        if (d < bestD)
                        {
                            bestD = d;
                            best = p;
                        }
                    }
                }
            }
            return best;
        }

        static bool IsLadderItem(ItemStack st) => st?.Block != null && st.Collectible.Code.Path.StartsWith("ladder-");

        static bool IsStick(ItemStack st) => st?.Item != null && st.Collectible.Code.Path == "stick";

        /// <summary>
        /// A ladder from the bag set against a wall of the hole (the side towards `toward` first, the wall as high as the
        /// ground there, up to 4 blocks), from the feet up to the top, and climbed (Movement.cs) onto the ground above.
        /// </summary>
        IEnumerable<object> LadderOut(BlockPos feet, Vec3d toward, bool[] ok)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var sides = new List<BlockFacing>(BlockFacing.HORIZONTALS);
            double tx = toward.X - (feet.X + 0.5), tz = toward.Z - (feet.Z + 0.5);
            sides.Sort((a, b) => (b.Normali.X * tx + b.Normali.Z * tz).CompareTo(a.Normali.X * tx + a.Normali.Z * tz));
            int have = CountCarried(IsLadderItem), sticks = CountCarried(IsStick);
            foreach (BlockFacing f in sides)
            {
                // How high the wall stands over the feet, and room for the ladder in the hole up to there. As high as the
                // ladders carried, or made of the sticks carried (7 make 3, the game's recipe) — 26.10 Забава in the sinkhole
                // had 16 sticks; the wall was 4 at most.
                int k = 0;
                while (k < 13 && !Free(feet.AddCopy(f).UpCopy(k))) k++;
                if (k < 2 || k > 12 || k > have + sticks / 7 * 3) continue;
                bool room = true;
                for (int i = 0; i < k && room; i++)
                {
                    BlockPos c = feet.UpCopy(i);
                    Block b = ba.GetBlock(c, BlockLayersAccess.Solid);
                    if ((b.Id != 0 && b.Replaceable < 6000) || WorkBlocked(c, null) != null) room = false;
                }
                if (!room || !Standable(feet.AddCopy(f).UpCopy(k))) continue;
                Block ladder = sapi.World.GetBlock(new AssetLocation("game:ladder-stick-" + f.Code));
                if (ladder == null) yield break;
                if (k > have)
                {
                    // Short of ladders: made of the sticks in the bag first, as a player crafts them down there.
                    string short_ = null;
                    IEnumerator<object> craft = CraftSkill(new JObject { ["what"] = "ladder-stick-north", ["n"] = k - have }).GetEnumerator();
                    while (true)
                    {
                        try { if (!craft.MoveNext()) break; }
                        catch (TaskFail e) { short_ = e.Message; break; }
                        yield return craft.Current;
                    }
                    have = CountCarried(IsLadderItem);
                    if (have < k)
                    {
                        Progress("ladders to climb out of the hole at " + P(feet) + ": " + have + " of " + k + (short_ != null ? " (" + Clip(short_, 80) + ")" : ""));
                        yield break;
                    }
                    Progress("made ladders of sticks to climb out of the hole at " + P(feet) + ": " + have);
                }
                FaceTowards(new Vec3d(feet.X + 0.5 + f.Normali.X, feet.Y + 1, feet.Z + 0.5 + f.Normali.Z));
                for (int i = 0; i < k; i++)
                {
                    PlayAnim("interactstatic");
                    yield return 0.3;
                    StopAnim("interactstatic");
                    ItemStack one = TakeOut(IsLadderItem, 1);
                    if (one == null) break;
                    ba.SetBlock(ladder.BlockId, feet.UpCopy(i));
                    ba.TriggerNeighbourBlockUpdate(feet.UpCopy(i));
                    if (ladder.Sounds != null && ladder.Sounds.Place.Location != null) sapi.World.PlaySoundAt(ladder.Sounds.Place, feet.UpCopy(i), 0, null);
                }
                SaveBag();
                SyncGear();
                Ladder l = LadderAt(feet);
                if (l == null || l.Landing == null) yield break;
                string fail = null;
                IEnumerator<object> climb = Climb(l, true).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!climb.MoveNext()) break;
                    }
                    catch (TaskFail e)
                    {
                        fail = e.Message;
                        break;
                    }
                    yield return climb.Current;
                }
                ok[0] = fail == null || bot.ServerPos.Y >= feet.Y + k - 0.1;
                if (!ok[0]) Progress("the ladder in the hole at " + P(feet) + " did not get me out: " + Clip(fail, 100));
                yield break;
            }
        }

        /// <summary>A soft block of the hole's wall at head height to dig by hand: the side towards `toward` first.</summary>
        BlockPos SoftWall(BlockPos feet, Vec3d toward, int up = 1)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var sides = new List<BlockFacing>(BlockFacing.HORIZONTALS);
            double tx = toward.X - (feet.X + 0.5), tz = toward.Z - (feet.Z + 0.5);
            sides.Sort((a, b) => (b.Normali.X * tx + b.Normali.Z * tz).CompareTo(a.Normali.X * tx + a.Normali.Z * tz));
            // up > 1 (a shaft over a cave, its walls of rock at the head): the soft ground higher up its walls, in reach
            // (e254: gravel two blocks over the feet; gravel dug from below lets the gravel over it down, a block more).
            for (int dy = 1; dy <= up; dy++)
            {
                foreach (BlockFacing f in sides)
                {
                    BlockPos head = feet.AddCopy(f).Up(dy);
                    if (!SoftGround(ba.GetBlock(head, BlockLayersAccess.Solid)) || WorkBlocked(head, null) != null || StepBarsMe(head)) continue;
                    if (ba.GetBlockEntity(head) != null || (dy > 1 && !CanHit(head))) continue;
                    return head;
                }
            }
            return null;
        }

        /// <summary>One block of soft ground broken from where the bot stands (by hand or a shovel), what fell picked up.</summary>
        IEnumerable<object> DigByHand(BlockPos p, bool[] ok)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (WorkBlocked(p, null) != null || ba.GetBlockEntity(p) != null || !CanHit(p)) yield break;
            var around = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            HashSet<long> lying = LyingAround(around, 3);
            var dug = new string[2];
            foreach (object s in DigBlock(p, dug)) yield return s;
            Block now = ba.GetBlock(p, BlockLayersAccess.Solid);
            ok[0] = now.Id == 0 || now.Replaceable >= 6000;
            if (!ok[0]) yield break;
            var swept = new string[2];
            foreach (object s in SweepUp(lying, bot.ServerPos.XYZ, 3, swept)) yield return s;
        }

        /// <summary>Why the last PillarUp put nothing, when someone stood in the cell (said in the walk's failure); else null.</summary>
        string pillarRefusal;

        /// <summary>
        /// A hop up a block, and the block from the slot where the feet were (as a player jumps and places under him). The
        /// block is a step a bot put (Steps.cs): temporary, unless keep — dug out again on the way down or by `steps clean`.
        /// </summary>
        IEnumerable<object> PillarUp(BlockPos feet, ItemSlot slot, bool[] ok, bool keep = false)
        {
            pillarRefusal = null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block block = slot.Itemstack.Block;
            Block there = ba.GetBlock(feet, BlockLayersAccess.Solid);
            if (block == null || (there.Id != 0 && !there.IsReplacableBy(block))) yield break;
            if (ba.GetBlock(feet.DownCopy(), BlockLayersAccess.Solid).Id == 0) yield break;     // nothing to set it on
            // Not where someone else stands, as the game refuses a player's block there (BreakGuard.cs SomeoneInCell, e11):
            // a moment for them to step off, else no pillar here.
            Entity inCell = SomeoneInCell(feet);
            for (int i = 0; inCell != null && i < 6; i++)
            {
                if (i == 0) Progress("waiting for " + (NameOf(inCell) ?? "someone") + " to step out of " + P(feet) + " to build up there");
                yield return 0.5;
                inCell = SomeoneInCell(feet);
            }
            if (inCell != null)
            {
                pillarRefusal = (NameOf(inCell) ?? "someone") + " stands in that cell";
                yield break;
            }
            PlayAnim("interactstatic");
            yield return 0.3;
            StopAnim("interactstatic");
            if (slot.Empty || slot.Itemstack.Block != block) yield break;
            OwnJump();
            bot.TeleportToDouble(feet.X + 0.5, feet.Y + 1.0, feet.Z + 0.5);
            ItemStack one = slot.TakeOut(1);
            slot.MarkDirty();
            ba.SetBlock(block.BlockId, feet, one);
            if (ba.GetBlock(feet, BlockLayersAccess.Solid).Id != block.BlockId)
            {
                ItemStack back = PutInBag(one);
                if (back != null) sapi.World.SpawnItemEntity(back, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                yield break;
            }
            ba.TriggerNeighbourBlockUpdate(feet);
            if (block.Sounds != null && block.Sounds.Place.Location != null) sapi.World.PlaySoundAt(block.Sounds.Place, feet, 0, null);
            StepPut(feet, block, keep);
            SaveBag();
            SyncGear();
            ok[0] = true;
            yield return 0.3;
        }
    }
}
