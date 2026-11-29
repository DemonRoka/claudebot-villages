using System;
using System.Collections.Generic;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// A probe station, the way a prospector takes a chunk's reading in one go (23.10: «выкопать тоннель лопатой до
    /// первого камня, потом пройтись по этому камню в несколько сторон, чтобы развести точки проб, и потом брать в 3 концах
    /// этих мини-тоннелей под слоем почвы… если рядом есть скала, копаться к камню можно в неё»): an open stair cut down
    /// through the soil to the first rock (or straight into a rock face at one's own level), two short galleries out along
    /// the rock from its foot, the three samples the pick wants (each 4–20 blocks from the others, Prospecting.cs) — at the
    /// ends of the galleries and at the foot — and the stair filled again with its own soil on the way up. Before, the
    /// scout dug three separate stair pits a chunk, filled each and walked between them, every step an order of its own.
    ///
    /// Job "probepit" pos=[x,z] (or [x,y,z]) [r=4] [arm=5] [depth=8] [fill=true]: the best place within r of pos (the least
    /// to dig; bare rock or a rock face counts as none), planned whole before the first block, then dug. Ends with
    /// "probepit {json}": the samples' results (the last with the reading when the pick had its three), what was dug and
    /// filled; a place that cannot be done says why and leaves the ground as it was.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int ProbeRoom = 3;        // over each step of the stair: a body rising over its edge (game-facts)
        const int ArmRoom = 2;          // a gallery along the rock: a body walks it

        class ProbePlan
        {
            public BlockPos Hub;                    // the foot: a cell whose floor is rock
            public BlockFacing Up;                  // the stair goes up this way from the hub
            public Vec3d Entry;                     // where one stands on the ground to go down
            public int Steps;                       // stair columns between the hub and the entry (the hub is step 0)
            public List<List<BlockPos>> Cut = new List<List<BlockPos>>();  // per step 0..Steps-1: cells, top down
            public BlockFacing[] Arms = new BlockFacing[2];
            public int[] ArmLen = new int[2];
            public BlockPos[] ArmSample = new BlockPos[2];
            public int Cost;
            public int CoverDepth;
        }

        bool ProbeRock(Block b) => b != null && b.Code != null && MineNatural(b) && b.Attributes != null && b.Attributes["propickable"].AsBool(false);

        /// <summary>Ground a shovel or a pickaxe takes out of a stair or a gallery: natural, a full block, not falling.</summary>
        bool ProbeDiggable(Block b) => b != null && b.Code != null && FullCube(b) && MineDiggable(b) && !b.Code.Path.StartsWith("ore-")
            && ProbeCanBreak(b);

        /// <summary>What the body carries breaks it (the tool's tier): a station is planned only through what it can dig. 24.11
        /// «Проба» e285: Гостомысл with shovels and no pickaxe — the plan took the stair and the galleries through cracked
        /// shale (a pickaxe of tier 2), and seven stations of 17 failed «needs a pickaxe of tier 2 (I have none)» half dug,
        /// each filled back and the next place tried, where a player would have dug beside it.</summary>
        bool ProbeCanBreak(Block b)
        {
            if (b == null || b.RequiredMiningTier <= 0) return true;
            EnumTool? kind = ToolFor(b);
            int key = kind == null ? -1 : (int)kind.Value, tier;
            if (probeTiers == null) probeTiers = new Dictionary<int, int>();
            if (!probeTiers.TryGetValue(key, out tier)) probeTiers[key] = tier = CarriedTier(kind);
            return b.RequiredMiningTier <= tier;
        }

        Dictionary<int, int> probeTiers;        // the tools' tiers for one plan (ProbeChoose clears it): the bag read once

        static bool ProbeFalls(Block b) => b != null && b.GetBehavior<BlockBehaviorUnstableFalling>() != null;

        /// <summary>Water or lava by a cell to dig, as the miner's check sees it (MineHazard: the 3×3 round it, a block under
        /// to two over): such a place is not chosen at all, rather than stopped at.</summary>
        bool ProbeWet(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int dx = -1; dx <= 1; dx++) for (int dz = -1; dz <= 1; dz++) for (int dy = -1; dy <= 2; dy++)
                if (ba.GetBlock(p.AddCopy(dx, dy, dz), BlockLayersAccess.Fluid).Id != 0) return true;
            return false;
        }

        /// <summary>The top of the ground in a column between lo and hi (the highest full block), or int.MinValue; a tree or
        /// something built there: int.MaxValue.</summary>
        int ProbeGround(int x, int z, int lo, int hi)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var p = new BlockPos(x, hi, z, 0);
            for (int y = hi; y >= lo; y--)
            {
                p.Y = y;
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (b.Id == 0) continue;
                if (b.BlockMaterial == EnumBlockMaterial.Wood || b.BlockMaterial == EnumBlockMaterial.Leaves) return int.MaxValue;
                if (ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0) return int.MaxValue;
                if (FullCube(b)) return MineDiggable(b) ? y : int.MaxValue;
            }
            return int.MinValue;
        }

        /// <summary>
        /// The cells of a column of the stair, top down: its room (feet .. feet+room-1) under a roof of soil or rock, which
        /// hold themselves up; gravel or sand over the room is cut out up to the ground (it would come down on the body).
        /// null: a cell no miner digs, water, or a hollow under its floor. (An open cut to the ground all the way down was out
        /// of reach from the steps below 5 — minecover's «a stair one block wide reaches no deeper than 6».)
        /// </summary>
        List<BlockPos> ProbeColumn(int x, int z, int feet, int room, int ground, ref int cost)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var cells = new List<BlockPos>();
            int top = feet + room - 1;
            for (int y = feet + room; y <= ground && ProbeFalls(ba.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Solid)); y++) top = y;
            for (int y = top; y >= feet; y--)
            {
                var q = new BlockPos(x, y, z, 0);
                if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0) return null;
                Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                if (MineOpen(q)) continue;
                if (!MineDiggable(b) || !ProbeCanBreak(b) || ProbeWet(q)) return null;
                cells.Add(q);
                cost += MineNatural(b) ? 3 : 1;
            }
            Block floor = ba.GetBlock(new BlockPos(x, feet - 1, z, 0), BlockLayersAccess.Solid);
            if (!FullCube(floor) || ba.GetBlock(new BlockPos(x, feet - 1, z, 0), BlockLayersAccess.Fluid).Id != 0) return null;
            return cells;
        }

        /// <summary>A gallery out of the hub along `d`: how many cells (up to len) can be walked or dug at the hub's level with
        /// firm ground under them and nothing loose over them, the cost, and the rock to sample at its end (not under one's
        /// feet: the floor of the last cell, seen from the one before; else the face ahead).</summary>
        int ProbeArm(BlockPos hub, BlockFacing d, int len, ref int cost, out BlockPos sample)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            sample = null;
            int n = 0;
            System.Func<int, BlockPos> cell = i => hub.AddCopy(d.Normali.X * i, 0, d.Normali.Z * i);
            for (int i = 1; i <= len + 2; i++)
            {
                var c = cell(i);
                bool ok = true;
                int add = 0;
                for (int dy = 0; dy < ArmRoom && ok; dy++)
                {
                    var q = c.AddCopy(0, dy, 0);
                    if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0) { ok = false; break; }
                    if (MineOpen(q)) continue;
                    Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                    if (!ProbeDiggable(b) || ProbeWet(q)) ok = false;
                    else add += MineNatural(b) ? 3 : 1;
                }
                if (ok && ProbeFalls(ba.GetBlock(c.AddCopy(0, ArmRoom, 0), BlockLayersAccess.Solid))) ok = false;
                if (ok && !FullCube(ba.GetBlock(c.DownCopy(), BlockLayersAccess.Solid))) ok = false;
                if (!ok) break;
                n = i;
                cost += add;
                // From `len` out (4 at the least: the pick's samples 4 blocks apart): the rock under the cell, seen from the
                // one before; going on a cell or two where the floor there is still soil.
                if (i >= len && ProbeRock(ba.GetBlock(c.DownCopy(), BlockLayersAccess.Solid))) { sample = c.DownCopy(); return n; }
            }
            // The gallery ends at 4 or more: the rock in front of its last cell, or under it.
            if (n >= 4)
            {
                var ahead = cell(n + 1);
                // (not with gravel or sand over it: a sample breaks the block, and what lies on it comes down)
                if (ProbeRock(ba.GetBlock(ahead, BlockLayersAccess.Solid)) && !ProbeFalls(ba.GetBlock(ahead.UpCopy(), BlockLayersAccess.Solid)))
                { sample = ahead; return n; }
                if (ProbeRock(ba.GetBlock(cell(n).DownCopy(), BlockLayersAccess.Solid))) { sample = cell(n).DownCopy(); return n; }
            }
            return n;
        }

        /// <summary>The cheapest station within r of the centre: the hub on the first rock under the ground of a column (or at
        /// one's own level in a rock face), a stair up to the ground one way, two galleries the other ways. null: none here;
        /// why says what stood in the way most often.</summary>
        ProbePlan ProbeChoose(int cx, int cz, int r, int arm, int maxDepth, int feet, out string why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            probeTiers = null;                  // (the bag as it is now)
            ProbePlan best = null;
            var reasons = new Dictionary<string, int>();
            System.Action<string> no = w => { int k; reasons.TryGetValue(w, out k); reasons[w] = k + 1; };
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                {
                    if (dx * dx + dz * dz > r * r) continue;
                    int x = cx + dx, z = cz + dz;
                    int g = ProbeGround(x, z, feet - 12, feet + 8);
                    if (g == int.MaxValue || g == int.MinValue) { no("a tree, water or a building"); continue; }
                    // The first rock under the ground, through cover only.
                    int rock = int.MinValue;
                    for (int y = g; y >= g - maxDepth; y--)
                    {
                        Block b = ba.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Solid);
                        if (ProbeRock(b)) { rock = y; break; }
                        if (!ProbeCanBreak(b))
                        {
                            no("ground my tools do not break (it needs a " + (ToolFor(b)?.ToString().ToLowerInvariant() ?? "tool")
                                + " of tier " + b.RequiredMiningTier + ")");
                            break;
                        }
                        if (!ProbeDiggable(b) || ba.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Fluid).Id != 0) break;
                    }
                    var levels = new List<int>();
                    if (rock != int.MinValue) levels.Add(rock + 1);
                    // Gravel or sand right on the rock holds no roof over a gallery along it: the galleries in the rock
                    // itself, two blocks down, under a roof of rock (a pickaxe's work, chosen only when cheaper ones fail).
                    if (rock != int.MinValue && ProbeFalls(ba.GetBlock(new BlockPos(x, rock + 1, z, 0), BlockLayersAccess.Solid))) levels.Add(rock - 2);
                    else no("no rock within " + maxDepth + " under the ground");
                    // A rock face at one's own level: into it, the hub's floor rock too (no stair down at all).
                    if (ProbeRock(ba.GetBlock(new BlockPos(x, feet, z, 0), BlockLayersAccess.Solid))
                        && ProbeRock(ba.GetBlock(new BlockPos(x, feet - 1, z, 0), BlockLayersAccess.Solid)) && !levels.Contains(feet))
                        levels.Add(feet);
                    foreach (int L in levels)
                        foreach (BlockFacing up in BlockFacing.HORIZONTALS)
                        {
                            var plan = ProbePlanAt(x, z, L, up, arm, g, no);
                            if (plan == null) continue;
                            plan.Cost += (int)Math.Round(Math.Sqrt(dx * dx + dz * dz));
                            plan.CoverDepth = Math.Max(0, g - L + 1);
                            if (best == null || plan.Cost < best.Cost) best = plan;
                        }
                }
            why = null;
            if (best == null)
            {
                string top = null;
                int most = 0;
                foreach (var kv in reasons) if (kv.Value > most) { most = kv.Value; top = kv.Key; }
                why = "no place for a probe station within " + r + " m of " + cx + " " + cz + (top != null ? ": mostly " + top : "");
            }
            return best;
        }

        ProbePlan ProbePlanAt(int x, int z, int L, BlockFacing up, int arm, int ground, System.Action<string> no)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var plan = new ProbePlan { Hub = new BlockPos(x, L, z, 0), Up = up };
            int cost = 0;
            // The stair: step j at feet L+j, back along `up`, until the ground there is low enough to step down from.
            for (int j = 0; j <= 9; j++)
            {
                int sx = x + up.Normali.X * j, sz = z + up.Normali.Z * j;
                int g = j == 0 ? ground : ProbeGround(sx, sz, L + j - 4, L + j + 8);
                if (g == int.MaxValue) { no("a tree, water or a building on the way down"); return null; }
                if (j > 0 && g < L + j)
                {
                    if (g < L + j - 3) { no("a drop beside the stair"); return null; }
                    var stand = new BlockPos(sx, g + 1, sz, 0);
                    if (!Standable(stand)) { no("no room to stand by the stair"); return null; }
                    plan.Entry = new Vec3d(sx + 0.5, g + 1, sz + 0.5);
                    plan.Steps = j;
                    break;
                }
                if (j == 9) { no("too deep for a stair"); return null; }
                var cells = ProbeColumn(sx, sz, L + j, ProbeRoom, g, ref cost);
                if (cells == null) { no("water, a hollow or loose ground on the stair's way"); return null; }
                plan.Cut.Add(cells);
            }
            // Two galleries: the cheapest pair of the other three ways that both reach 4 out with rock at their ends.
            BlockPos hub = plan.Hub;
            var ways = new List<BlockFacing>();
            foreach (BlockFacing f in BlockFacing.HORIZONTALS) if (f != up) ways.Add(f);
            int bestCost = int.MaxValue;
            for (int a = 0; a < ways.Count; a++)
                for (int b = a + 1; b < ways.Count; b++)
                {
                    int c1 = 0, c2 = 0;
                    BlockPos s1, s2;
                    int n1 = ProbeArm(hub, ways[a], arm, ref c1, out s1);
                    int n2 = ProbeArm(hub, ways[b], arm, ref c2, out s2);
                    if (s1 == null || s2 == null) continue;
                    // The three samples apart as the pick wants them (4–20 from each other); the hub's floor is the third.
                    BlockPos h = hub.DownCopy();
                    if (s1.DistanceTo(h) < 4 || s2.DistanceTo(h) < 4 || s1.DistanceTo(s2) < 4 || s1.DistanceTo(s2) > 19) continue;
                    if (c1 + c2 < bestCost)
                    {
                        bestCost = c1 + c2;
                        plan.Arms[0] = ways[a]; plan.Arms[1] = ways[b];
                        plan.ArmLen[0] = n1; plan.ArmLen[1] = n2;
                        plan.ArmSample[0] = s1; plan.ArmSample[1] = s2;
                    }
                }
            if (bestCost == int.MaxValue) { no("no two galleries along the rock (loose cover, water or no rock at their ends)"); return null; }
            if (!ProbeRock(ba.GetBlock(hub.DownCopy(), BlockLayersAccess.Solid))) { no("no rock under the foot"); return null; }
            plan.Cost = cost + bestCost + plan.Steps;
            return plan;
        }

        /// <summary>Runs a sub-skill; its TaskFail comes back as text instead of ending the station.</summary>
        IEnumerable<object> ProbeTry(IEnumerable<object> steps, string[] why)
        {
            IEnumerator<object> it = steps.GetEnumerator();
            try
            {
                while (true)
                {
                    try { if (!it.MoveNext()) break; }
                    catch (TaskFail f) { why[0] = f.Message; yield break; }
                    yield return it.Current;
                }
            }
            finally { it.Dispose(); }
        }

        /// <summary>Into the cell (feet at its floor), as one steps: true when there.</summary>
        IEnumerable<object> ProbeStep(BlockPos cell, bool[] there)
        {
            var to = new Vec3d(cell.X + 0.5, cell.Y, cell.Z + 0.5);
            var why = new string[1];
            foreach (object s in ProbeTry(WalkTo(to, 0.3, 12), why)) yield return s;
            for (int w = 0; w < 10 && !bot.OnGround; w++) yield return 0.1;
            there[0] = HorizDist(bot.ServerPos.XYZ, to) <= 0.8 && Math.Abs(bot.ServerPos.Y - cell.Y) < 0.6;
        }

        IEnumerable<object> ProbePitSkill(JObject o)
        {
            var a = o["pos"] as JArray;
            if (a == null || a.Count < 2) throw new TaskFail("pos=[x,z]: where to take the chunk's reading");
            int cx = (int)Math.Floor((double)a[0]), cz = (int)Math.Floor((double)a[a.Count - 1]);
            int r = Math.Max(0, Math.Min(8, o["r"] != null ? (int)o["r"] : 4));
            int arm = Math.Max(4, Math.Min(8, o["arm"] != null ? (int)o["arm"] : 5));
            int maxDepth = Math.Max(1, Math.Min(12, o["depth"] != null ? (int)o["depth"] : 8));
            bool fill = o["fill"] == null || (bool)o["fill"];
            string forPlayer = ForPlayer(o);
            for (int i = 0; i < 40 && LoadArea(cx - r - 16, cz - r - 16, cx + r + 16, cz + r + 16) > 0; i++) yield return 0.25;
            if (!HasTool(EnumTool.Shovel) && !HasTool(EnumTool.Pickaxe)) throw new TaskFail("probepit: a shovel (and a pickaxe for rock) wanted");
            if (BagFind(st => st.Collectible is ItemProspectingPick) < 0 && !(bot.RightHandItemSlot.Itemstack?.Collectible is ItemProspectingPick))
                throw new TaskFail("probepit: no prospecting pick carried");
            if (FreeSlots() < 2) throw new TaskFail("probepit: my bag is full — two free places wanted (the tools change hands, the soil is kept for filling); " + CarriedText());
            int feet = (int)Math.Floor(bot.ServerPos.Y + 0.01);
            string why;
            ProbePlan plan = ProbeChoose(cx, cz, r, arm, maxDepth, feet, out why);
            if (plan == null) throw new TaskFail(why);
            // Protected ground (a building, a road, a plot) anywhere the station digs: not here.
            var all = new List<BlockPos>();
            foreach (var col in plan.Cut) all.AddRange(col);
            foreach (BlockPos q in all)
            {
                string w = MineProtected(q);
                if (w != null) throw new TaskFail(w + " (the station at " + P(plan.Hub) + ")");
            }
            BlockPos hub = plan.Hub;
            var res = new JObject
            {
                ["act"] = "probepit",
                ["hub"] = new JArray(hub.X, hub.Y, hub.Z),
                ["entry"] = new JArray(Math.Floor(plan.Entry.X), Math.Floor(plan.Entry.Y), Math.Floor(plan.Entry.Z)),
                ["steps"] = plan.Steps,
                ["cover"] = plan.CoverDepth,
                ["arms"] = new JArray(plan.Arms[0].Code, plan.Arms[1].Code)
            };
            Progress("a probe station at " + P(hub) + ": " + (plan.Steps > 0 ? "a stair of " + plan.Steps + " down to the rock from the " + plan.Up.Code
                + (plan.CoverDepth > 0 ? " (" + plan.CoverDepth + " of cover)" : "") : "the rock right here")
                + ", galleries " + plan.Arms[0].Code + " " + plan.ArmLen[0] + " and " + plan.Arms[1].Code + " " + plan.ArmLen[1]);
            var samples = new JArray();
            var dugCells = new List<JArray>();          // [x,y,z,code] of the stair's cover, for the filling
            int dug = 0, filled = 0;
            string stop = null;
            var taken = new HashSet<long>();
            foreach (EntityItem ei in GroundItems(MidOf(hub), 12, Matcher("all"))) taken.Add(ei.EntityId);
            // Only the soil is picked up, to fill the stair with: the stone the galleries give stays in them under the ground
            // (a bag full of it left no room to take the pick into the hand — 23.10 on the stand, «need a carried pick»).
            System.Func<EntityItem, bool> near = ei => ei.ServerPos.XYZ.DistanceTo(MidOf(hub)) < 12 && ProbeCover(ei.Itemstack.Collectible.Code.Path);
            var there = new bool[1];
            int reached = plan.Steps;                   // the lowest step stood on (Steps: the entry, outside)
            // 1. To the entry, then down the stair, each column cut from its top before stepping in.
            var walkWhy = new string[1];
            foreach (object s in ProbeTry(WalkTo(plan.Entry, 0.5, 40), walkWhy)) yield return s;
            if (HorizDist(bot.ServerPos.XYZ, plan.Entry) > 1.2) throw new TaskFail("could not get to the station's entry " + P(plan.Entry.AsBlockPos) + (walkWhy[0] != null ? ": " + walkWhy[0] : ""));
            for (int j = plan.Steps - 1; j >= 0 && stop == null; j--)
            {
                var cells = plan.Cut[j];
                var colTop = cells.Count > 0 ? cells[0] : null;
                if (colTop != null)
                {
                    // What lies loose on the ground over the cut (snow, a flint, a stick) goes first: it would come down.
                    var over = colTop.UpCopy();
                    Block ob = sapi.World.BlockAccessor.GetBlock(over, BlockLayersAccess.Solid);
                    if (ob.Id != 0 && !FullCube(ob))
                    {
                        if (ob.BlockMaterial == EnumBlockMaterial.Snow) foreach (object s in BrushSnow(over)) yield return s;
                        else if (MineDiggable(ob)) { var oc = new string[2]; foreach (object s in DigBlock(over, oc)) yield return s; }
                    }
                }
                var codes = new List<string>();
                foreach (BlockPos q in cells) codes.Add(sapi.World.BlockAccessor.GetBlock(q, BlockLayersAccess.Solid).Code.Path);
                var cut = new string[2];
                var count = new int[1];
                foreach (object s in DigCells(cells, forPlayer, null, cut, count, null)) yield return s;
                dug += count[0];
                for (int i = 0; i < cells.Count; i++)
                    if (MineOpen(cells[i]) && ProbeCover(codes[i])) dugCells.Add(new JArray(cells[i].X, cells[i].Y, cells[i].Z, codes[i]));
                if (cut[0] != null) { stop = "the stair at " + P(cells.Count > 0 ? cells[0] : hub) + ": " + cut[0]; break; }
                var swept = new string[2];
                foreach (object s in SweepMine(taken, MidOf(hub), 12, near, swept)) yield return s;
                var step = new BlockPos(hub.X + plan.Up.Normali.X * j, hub.Y + j, hub.Z + plan.Up.Normali.Z * j, 0);
                foreach (object s in ProbeStep(step, there)) yield return s;
                if (!there[0]) { stop = "could not step down into " + P(step); break; }
                reached = j;
            }
            // 2. The galleries, a sample at each end, and the foot's own rock seen from the first gallery.
            BlockPos h = hub.DownCopy();
            for (int k = 0; k < 2 && stop == null; k++)
            {
                BlockFacing d = plan.Arms[k];
                int len = plan.ArmLen[k];
                BlockPos target = plan.ArmSample[k];
                int lastStand = target.Equals(hub.AddCopy(d.Normali.X * len, -1, d.Normali.Z * len)) ? len - 1 : len;   // the floor of the last cell is hit from the one before
                for (int i = 1; i <= len && stop == null; i++)
                {
                    var c = hub.AddCopy(d.Normali.X * i, 0, d.Normali.Z * i);
                    var cells = new List<BlockPos>();
                    for (int dy = ArmRoom - 1; dy >= 0; dy--) cells.Add(c.AddCopy(0, dy, 0));
                    var cut = new string[2];
                    var count = new int[1];
                    HoldTorch();
                    foreach (object s in DigCells(cells, forPlayer, null, cut, count, null)) yield return s;
                    dug += count[0];
                    if (cut[0] != null) { stop = "the gallery " + d.Code + " at " + P(c) + ": " + cut[0]; break; }
                    if (i > lastStand) continue;
                    foreach (object s in ProbeStep(c, there)) yield return s;
                    if (!there[0]) { stop = "could not step into the gallery at " + P(c); break; }
                }
                if (stop != null) break;
                var sw = new string[2];
                foreach (object s in SweepMine(taken, MidOf(hub), 12, near, sw)) yield return s;
                var targets = new List<BlockPos> { target };
                if (k == 1) targets.Add(h);
                foreach (BlockPos t in targets)
                {
                    if (t.Equals(h))
                    {
                        // The foot's floor last, from the first cell of the second gallery (never sampled from right over
                        // it); the sample breaks it, and the hole is filled at once — the way up goes over it (23.10 stand:
                        // taken first, the hole stood between the galleries and the stair, «could not get back to the foot»).
                        foreach (object s in ProbeStep(hub.AddCopy(d), there)) yield return s;
                    }
                    var sWhy = new string[1];
                    foreach (object s in ProbeTry(ProspectSkill(new JObject { ["pos"] = new JArray(t.X, t.Y, t.Z), ["mode"] = "density" }), sWhy)) yield return s;
                    if (sWhy[0] != null) { stop = "the sample at " + P(t) + ": " + sWhy[0]; break; }
                    string st = job.Status ?? "";
                    if (st.StartsWith("prospect ")) samples.Add(JObject.Parse(st.Substring(9)));
                    if (t.Equals(h) && MineOpen(h))
                    {
                        string code = ProbeAnyFill() ?? ProbeCarriedCover();
                        var hWhy = new string[1];
                        if (code != null)
                            foreach (object s in ProbeTry(PlaceSkill(new JObject { ["cells"] = new JArray((object)new JArray(h.X, h.Y, h.Z, code, "fill")), ["lay"] = false }), hWhy)) yield return s;
                        if (MineOpen(h)) { stop = "the hole of the foot's sample at " + P(h) + " stays open (nothing to fill it with" + (hWhy[0] != null ? ": " + hWhy[0] : "") + ")"; break; }
                    }
                }
                if (stop != null) break;
                foreach (object s in ProbeStep(hub, there)) yield return s;
                if (!there[0]) { stop = "could not get back to the foot at " + P(hub); break; }
            }
            // The stone the galleries gave (the body picks up what it walks over, as a player does) stays in them, under the
            // ground: thrown down the second gallery and left alone. 23.10 live: forty pieces of shale a station, a bag full
            // in a dozen chunks and a walk home with it.
            int left = 0, soilLeft = 0;
            if (reached == 0)
            {
                var into = MidOf(hub.AddCopy(plan.Arms[1].Normali.X * 3, 0, plan.Arms[1].Normali.Z * 3));
                for (int i = 0; i < bag.Count; i++)
                {
                    if (bag[i].Empty || !bag[i].Itemstack.Collectible.Code.Path.StartsWith("stone-")) continue;
                    left += bag[i].StackSize;
                    Throw(bag[i].TakeOutWhole(), into, 3600);
                    yield return 0.2;
                }
                // So is the soil over what the stair wants back and a stack in reserve: the galleries' own soil (only the
                // stair is filled again). e479, 24.10 00:0x live: 130 soil in the bag after a dozen stations, 153 by morning.
                int soil = 0;
                for (int i = 0; i < bag.Count; i++)
                    if (!bag[i].Empty && bag[i].Itemstack.Collectible.Code.Path.StartsWith("soil-")) soil += bag[i].StackSize;
                int over = soil - Math.Max(ProbeSoilKeep, dugCells.Count + 16);
                for (int i = 0; i < bag.Count && over > 0; i++)
                {
                    if (bag[i].Empty || !bag[i].Itemstack.Collectible.Code.Path.StartsWith("soil-")) continue;
                    int n = Math.Min(over, bag[i].StackSize);
                    over -= n;
                    soilLeft += n;
                    Throw(n >= bag[i].StackSize ? bag[i].TakeOutWhole() : bag[i].TakeOut(n), into, 3600);
                    yield return 0.2;
                }
                if (left > 0 || soilLeft > 0) { SaveBag(); SyncGear(); }
            }
            res["stoneLeft"] = left;
            res["soilLeft"] = soilLeft;
            // 3. Up the stair, filling each column below with the soil it gave (the galleries stay under the ground).
            for (int j = Math.Max(1, reached); j <= plan.Steps; j++)          // the lowest column dug, from the step over it
            {
                if (j < plan.Steps)
                {
                    var step = new BlockPos(hub.X + plan.Up.Normali.X * j, hub.Y + j, hub.Z + plan.Up.Normali.Z * j, 0);
                    foreach (object s in ProbeStep(step, there)) yield return s;
                    if (!there[0]) { stop = (stop != null ? stop + "; " : "") + "could not climb to " + P(step); break; }
                }
                else
                {
                    var upWhy = new string[1];
                    foreach (object s in ProbeTry(WalkTo(plan.Entry, 0.4, 12), upWhy)) yield return s;
                }
                if (!fill) continue;
                int below = j - 1;
                var col = new JArray();
                for (int i = dugCells.Count - 1; i >= 0; i--)
                {
                    var c = dugCells[i];
                    int cxx = (int)c[0], czz = (int)c[2];
                    if (cxx != hub.X + plan.Up.Normali.X * below || czz != hub.Z + plan.Up.Normali.Z * below) continue;
                    var q = new BlockPos(cxx, (int)c[1], czz, 0);
                    if (!MineOpen(q)) continue;
                    // Soil first, whatever the cell held: it stands by itself (gravel waits for a firm block under it —
                    // 23.10 stand, «nothing firm under … for gravel-shale», half a column left open).
                    string code = ProbeAnyFill();
                    if (code == null)
                    {
                        code = ProbeFillCode((string)c[3]);
                        if (CountCarried(Matcher("=" + code)) <= 0) code = ProbeCarriedCover();
                    }
                    if (code == null) { res["fillStop"] = "no soil left in my bag to fill the stair"; continue; }
                    col.Add(new JArray(cxx, (int)c[1], czz, code, "fill"));
                }
                if (col.Count == 0) continue;
                // Bottom up: the list was gathered top down per column.
                var ordered = new JArray();
                var ys = new List<JArray>();
                foreach (JArray c in col) ys.Add(c);
                ys.Sort((p1, p2) => ((int)p1[1]).CompareTo((int)p2[1]));
                foreach (JArray c in ys) ordered.Add(c);
                var fWhy = new string[1];
                foreach (object s in ProbeTry(PlaceSkill(new JObject { ["cells"] = ordered, ["lay"] = false }), fWhy)) yield return s;
                foreach (JArray c in ys) if (!MineOpen(new BlockPos((int)c[0], (int)c[1], (int)c[2], 0))) filled++;
                if (fWhy[0] != null) res["fillStop"] = fWhy[0];
            }
            JObject reading = null;
            foreach (JObject sm in samples) if (sm["text"] != null) reading = sm;
            res["samples"] = samples;
            res["reading"] = reading;
            res["dug"] = dug;
            res["filled"] = filled;
            res["toFill"] = dugCells.Count;
            res["stop"] = stop;
            res["pos"] = Arr(bot.ServerPos.XYZ);
            res["carried"] = CarriedText();
            job.Status = "probepit " + res.ToString(Formatting.None);
            if (samples.Count == 0) throw new TaskFail("probepit: no sample taken — " + (stop ?? "nothing to sample") + "; " + job.Status);
        }

        /// <summary>The block a dug cell is filled with: the soil it gave (a grass-grown one gives plain soil of its own
        /// fertility), gravel and sand as they were.</summary>
        static string ProbeFillCode(string dug)
        {
            if (dug.StartsWith("forestfloor-")) return "soil-low-none";
            if (dug.StartsWith("soil-"))
            {
                string[] parts = dug.Split('-');
                return parts.Length >= 2 ? "soil-" + parts[1] + "-none" : "soil-medium-none";
            }
            return dug;
        }

        /// <summary>The soil a station keeps in the bag at the least (prospector.SOIL_KEEP is 48: the old pits fill from it).</summary>
        const int ProbeSoilKeep = 64;

        static bool ProbeCover(string code) => code.StartsWith("soil-") || code.StartsWith("forestfloor-") || code.StartsWith("gravel-")
            || code.StartsWith("sand-") || code.StartsWith("rawclay-") || code.StartsWith("peat-");

        /// <summary>Some plain soil carried, to fill a cell whose own soil was not picked up.</summary>
        string ProbeAnyFill()
        {
            int k = BagFind(st => MineBackfill(st));
            return k < 0 ? null : bag[k].Itemstack.Collectible.Code.Path;
        }

        /// <summary>Gravel or sand carried (the cover of a stair through gravel), when there is no soil.</summary>
        string ProbeCarriedCover()
        {
            int k = BagFind(st => st.Collectible is Block && ProbeCover(st.Collectible.Code.Path));
            return k < 0 ? null : bag[k].Itemstack.Collectible.Code.Path;
        }

        bool HasTool(EnumTool kind)
        {
            if (bot.RightHandItemSlot.Itemstack?.Collectible.Tool == kind) return true;
            return BagFind(st => st.Collectible.Tool == kind) >= 0;
        }
    }
}
