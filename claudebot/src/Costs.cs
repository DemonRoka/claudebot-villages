using System;
using System.Collections.Generic;
using System.Reflection;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// What a step costs the bot's path search (10.10, the admin's wish: «маршрут — с учётом стоимости клеток»). The
    /// game's A* adds Block.GetTraversalCost of the ground and of what the feet stand in; the bot searches as a land
    /// creature (EnumAICreatureType.LandCreature): a cell costs by its walking speed, (1 − speed)·2 — a stone path
    /// (1,3) −0,6, so the bots keep to roads, berry bushes, snow and cobwebs dearer — a burning coal pile 10000, lava
    /// 99999; fires are walls to it (below). Not as a humanoid: the game then adds 1 for the air of every cell as well,
    /// its distance guess leads the search half as well, and a 40 m way through the forest found no path within its
    /// nodes (sandbox 42421).
    /// </summary>
    public partial class ClaudeBotSystem
    {

        // Fire, as the search sees it (the costs alone did not keep the bots out of it, 10.10):
        //  - a burning firepit, the fire block and a smouldering charcoal pit have no collision box, and the game's A*
        //    asks only the ground under the feet and the fluid in a cell: their own cost never counted. For the time of a
        //    search they are solid cubes that cannot be stood on (CanStep false: neither through them nor over them), as
        //    DoorsForSearch does with doors; not when the way ends at a fire (cooking, resting by it);
        //  - a burning pit kiln: the game's cost asks the ground storage's own burning flag, which a lit kiln never sets
        //    (its fire is BEBehaviorBurning, in the cell above it), so it cost no more than grass and Тихон died crossing
        //    one in the sandbox. Those round the way are two cells high to the search (the kiln and its fire), and no pit
        //    kiln can be stood on while one burns there.
        static Block[] hotBlocks;
        static Cuboidf[][] hotBoxes;
        static bool[] hotSteps;
        static bool hotTyped;
        static int hotDepth;
        static Block signpostBlock;
        static bool signpostStep, signpostStepSet;
        static Cuboidf[] signpostBoxes;
        static readonly Cuboidf[] SignpostSearchBoxes = { new Cuboidf(0, 0, 0, 1, 2, 1) };
        static Block kilnBlock;
        static bool kilnStep, kilnStepSet;
        static FieldInfo kilnBoxesField;
        static readonly List<BlockEntityGroundStorage> hotKilns = new List<BlockEntityGroundStorage>();
        static readonly List<Cuboidf[]> hotKilnBoxes = new List<Cuboidf[]>();
        static readonly Cuboidf[] SolidCube = { new Cuboidf(0, 0, 0, 1, 1, 1) };
        static readonly Cuboidf[] KilnFireBoxes = { new Cuboidf(0, 0, 0, 1, 2, 1) };

        /// <summary>
        /// Fires solid to the path search from start to end now; false when nothing changed (no fire round the way, or a
        /// search inside a search: already so). Each true is undone by HotPutBack.
        /// </summary>
        bool HotForSearch(BlockPos start, BlockPos end)
        {
            if (hotDepth > 0) return false;
            if (hotBlocks == null)
            {
                var list = new List<Block>();
                foreach (string code in new[] { "firepit-lit", "fire", "charcoalpit" })
                {
                    Block b = sapi.World.GetBlock(new AssetLocation("game", code));
                    if (b != null && b.Id != 0) list.Add(b);
                }
                hotBlocks = list.ToArray();
                hotBoxes = new Cuboidf[hotBlocks.Length][];
                hotSteps = new bool[hotBlocks.Length];
                kilnBlock = sapi.World.GetBlock(new AssetLocation("game", "pitkiln"));
                signpostBlock = sapi.World.GetBlock(new AssetLocation("game", "signpost"));
                kilnBoxesField = typeof(BlockEntityGroundStorage).GetField("colBoxes", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
            }
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // AStar adds a tall block's collision-box height to its step allowance.
            // This makes the two-metre signpost an apparent stepping stone. It is
            // an obstacle even beside the fire where the walker intends to stop.
            if (signpostBlock != null && signpostBlock.Id != 0)
            {
                signpostStep = signpostBlock.CanStep;
                signpostBoxes = signpostBlock.CollisionBoxes;
                signpostBlock.CollisionBoxes = SignpostSearchBoxes;
                signpostBlock.CanStep = false;
                signpostStepSet = true;
            }
            bool atFire = false;
            if (end != null)
            {
                for (int dx = -1; dx <= 1 && !atFire; dx++)
                    for (int dz = -1; dz <= 1 && !atFire; dz++)
                        for (int dy = -1; dy <= 0; dy++)
                        {
                            Block at = ba.GetBlock(new BlockPos(end.X + dx, end.Y + dy, end.Z + dz, 0));
                            if (Array.IndexOf(hotBlocks, at) >= 0) atFire = true;
                        }
            }
            if (!atFire)
            {
                for (int i = 0; i < hotBlocks.Length; i++)
                {
                    hotBoxes[i] = hotBlocks[i].CollisionBoxes;
                    hotSteps[i] = hotBlocks[i].CanStep;
                    hotBlocks[i].CollisionBoxes = SolidCube;
                    hotBlocks[i].CanStep = false;
                }
                hotTyped = true;
            }
            try
            {
                if (kilnBoxesField != null && start != null && end != null) KilnsForSearch(start, end);
            }
            catch (Exception e)
            {
                Log("path costs: the kilns round the way were not looked at (" + e.Message + ")");
            }
            if (!hotTyped && hotKilns.Count == 0 && !signpostStepSet) return false;
            hotDepth++;
            return true;
        }

        /// <summary>Burning pit kilns within 24 blocks of the way: two cells high, none to be stood on.</summary>
        void KilnsForSearch(BlockPos a, BlockPos b)
        {
            int x1 = Math.Min(a.X, b.X) - 24, x2 = Math.Max(a.X, b.X) + 24;
            int z1 = Math.Min(a.Z, b.Z) - 24, z2 = Math.Max(a.Z, b.Z) + 24;
            int y1 = Math.Min(a.Y, b.Y) - 6, y2 = Math.Max(a.Y, b.Y) + 6;
            int cs = GlobalConstants.ChunkSize;
            if (chunkEntitiesProp == null) chunkEntitiesProp = typeof(IWorldChunk).GetProperty("BlockEntities");
            if (chunkEntitiesProp == null) return;
            for (int cx = FloorDiv(x1, cs); cx <= FloorDiv(x2, cs); cx++)
                for (int cz = FloorDiv(z1, cs); cz <= FloorDiv(z2, cs); cz++)
                    for (int cy = FloorDiv(y1, cs); cy <= FloorDiv(y2, cs); cy++)
                    {
                        IWorldChunk ch = sapi.World.BlockAccessor.GetChunk(cx, cy, cz);
                        var all = ch == null ? null : chunkEntitiesProp.GetValue(ch) as System.Collections.IDictionary;
                        if (all == null) continue;
                        foreach (object o in all.Values)
                        {
                            var g = o as BlockEntityGroundStorage;
                            if (g == null || g.Pos.X < x1 || g.Pos.X > x2 || g.Pos.Z < z1 || g.Pos.Z > z2 || g.Pos.Y < y1 || g.Pos.Y > y2) continue;
                            var k = g as BlockEntityPitKiln;
                            if (k == null)
                            {
                                // A pile lower than a block (firewood in a woodshed half taken): the search stepped onto it,
                                // and from up there the way off went under a beam the head met (13.10 Гордей on a pile at
                                // 505504 118 507993, six minutes «caught on the way»). Two cells high to the search, as a
                                // burning kiln: walked round. Low things (a bowl, a few bricks) and full piles stay as they are.
                                var boxes = kilnBoxesField.GetValue(g) as Cuboidf[];
                                double top = 0;
                                if (boxes != null)
                                {
                                    foreach (Cuboidf c in boxes)
                                    {
                                        if (c != null) top = Math.Max(top, c.Y2);
                                    }
                                }
                                if (top < 0.3 || top > 0.95) continue;
                                hotKilns.Add(g);
                                hotKilnBoxes.Add(boxes);
                                kilnBoxesField.SetValue(g, KilnFireBoxes);
                                continue;
                            }
                            BEBehaviorBurning fire = k.GetBehavior<BEBehaviorBurning>();
                            if (!k.Lit && (fire == null || !fire.IsBurning)) continue;
                            hotKilns.Add(k);
                            hotKilnBoxes.Add(kilnBoxesField.GetValue(k) as Cuboidf[]);
                            kilnBoxesField.SetValue(k, KilnFireBoxes);
                            FireNeighboursDear(k.Pos.UpCopy());     // its fire reaches 0.125 into the cells round it (Wounds.cs)
                        }
                    }
            if (hotKilns.Count > 0 && kilnBlock != null && !kilnStepSet)
            {
                kilnStep = kilnBlock.CanStep;
                kilnBlock.CanStep = false;
                kilnStepSet = true;
            }
        }

        /// <summary>
        /// The traverser's waypoints beside a fire go to the far side of their cell (0.7 off the fire's edge): a burning
        /// pit kiln burns what comes within 0.125 of the cell above it (BEBehaviorBurning's fireCuboid), and the search
        /// puts the body as near as 0.3 to a wall. The last point (where the bot was sent) stays where it is.
        /// </summary>
        void KeepOffFires()
        {
            var list = traverserWaypoints == null ? null : traverserWaypoints.GetValue(bot.wppathTraverser) as System.Collections.IList;
            if (list == null || list.Count < 2) return;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int i = 0; i < list.Count - 1; i++)
            {
                var w = list[i] as Vec3d;
                if (w == null) continue;
                int cx = (int)Math.Floor(w.X), cy = (int)Math.Floor(w.Y + 0.01), cz = (int)Math.Floor(w.Z);
                double fx = w.X - cx, fz = w.Z - cz;
                bool near = false;
                for (int dx = -1; dx <= 1; dx++)
                    for (int dz = -1; dz <= 1; dz++)
                    {
                        if ((dx == 0 && dz == 0) || !FireAt(ba, cx + dx, cy, cz + dz)) continue;
                        near = true;
                        if (dx < 0) fx = Math.Max(fx, 0.7);
                        else if (dx > 0) fx = Math.Min(fx, 0.3);
                        if (dz < 0) fz = Math.Max(fz, 0.7);
                        else if (dz > 0) fz = Math.Min(fz, 0.3);
                    }
                if (!near) continue;
                // Not against something in the cell beyond (07.11 «Брод» №38: a clay mould there — the body caught on it at
                // 0.3 and its steps back went into the fire): the cell's middle clears the fire too (0.2 to spare).
                if (fx > 0.5 && !Free(new BlockPos(cx + 1, cy, cz, 0))) fx = 0.5;
                if (fx < 0.5 && !Free(new BlockPos(cx - 1, cy, cz, 0))) fx = 0.5;
                if (fz > 0.5 && !Free(new BlockPos(cx, cy, cz + 1, 0))) fz = 0.5;
                if (fz < 0.5 && !Free(new BlockPos(cx, cy, cz - 1, 0))) fz = 0.5;
                w.X = cx + fx;
                w.Z = cz + fz;
            }
        }

        /// <summary>
        /// Two blocks or more off a fire at pos (a pit kiln just lit: its fire is the cell above it): to the nearest
        /// cell one can stand in out there, when the bot is nearer. A way that cannot be walked leaves it where it is.
        /// </summary>
        IEnumerable<object> StepBackFromFire(BlockPos pos)
        {
            if (bot == null || HorizDist(bot.ServerPos.XYZ, new Vec3d(pos.X + 0.5, bot.ServerPos.Y, pos.Z + 0.5)) >= 2.2) yield break;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int fy = (int)Math.Floor(bot.ServerPos.Y + 0.01);
            BlockPos best = null;
            double bestD = double.MaxValue;
            for (int dx = -3; dx <= 3; dx++)
                for (int dz = -3; dz <= 3; dz++)
                {
                    // WalkTo accepts a half-block tolerance. A target two cells
                    // away can leave the body only 1.5m from the fire; use the
                    // outer ring so the final position still has a safety margin.
                    if (Math.Max(Math.Abs(dx), Math.Abs(dz)) < 3) continue;
                    for (int dy = -1; dy <= 1; dy++)
                    {
                        var c = new BlockPos(pos.X + dx, fy + dy, pos.Z + dz, 0);
                        if (!Standable(c) || ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0
                            || FireAt(ba, c.X, c.Y, c.Z) || FireAt(ba, c.X, c.Y - 1, c.Z)) continue;
                        double d = HorizDist(bot.ServerPos.XYZ, new Vec3d(c.X + 0.5, c.Y, c.Z + 0.5)) + Math.Abs(dy);
                        if (d < bestD)
                        {
                            bestD = d;
                            best = c;
                        }
                    }
                }
            if (best == null) yield break;
            IEnumerator<object> walk = WalkTo(new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5), 0.5).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!walk.MoveNext()) break;
                }
                catch (TaskFail)
                {
                    break;
                }
                yield return walk.Current;
            }
        }

        /// <summary>Fire at the feet's height in the column x,z: a lit firepit, fire, a smouldering charcoal pit, or a
        /// burning pit kiln (its fire is the cell above it).</summary>
        bool FireAt(IBlockAccessor ba, int x, int y, int z)
        {
            Block block = ba.GetBlock(new BlockPos(x, y, z, 0));
            if (hotBlocks != null && Array.IndexOf(hotBlocks, block) >= 0) return true;
            // Rest can run before the first path search populates hotBlocks.
            if (hotBlocks == null && block.Code != null &&
                (block.Code.Path == "firepit-lit" || block.Code.Path == "fire" || block.Code.Path == "charcoalpit")) return true;
            for (int dy = -1; dy <= 0; dy++)
            {
                var k = ba.GetBlockEntity(new BlockPos(x, y + dy, z, 0)) as BlockEntityPitKiln;
                if (k == null) continue;
                BEBehaviorBurning fire = k.GetBehavior<BEBehaviorBurning>();
                if (k.Lit || (fire != null && fire.IsBurning)) return true;
            }
            return false;
        }

        void HotPutBack()
        {
            if (hotDepth == 0) return;
            hotDepth--;
            if (signpostStepSet)
            {
                signpostBlock.CanStep = signpostStep;
                signpostBlock.CollisionBoxes = signpostBoxes;
                signpostStepSet = false;
            }
            if (hotTyped)
            {
                for (int i = 0; i < hotBlocks.Length; i++)
                {
                    hotBlocks[i].CollisionBoxes = hotBoxes[i];
                    hotBlocks[i].CanStep = hotSteps[i];
                }
                hotTyped = false;
            }
            for (int i = 0; i < hotKilns.Count; i++) kilnBoxesField.SetValue(hotKilns[i], hotKilnBoxes[i]);
            hotKilns.Clear();
            hotKilnBoxes.Clear();
            if (kilnStepSet)
            {
                kilnBlock.CanStep = kilnStep;
                kilnStepSet = false;
            }
        }
    }
}
