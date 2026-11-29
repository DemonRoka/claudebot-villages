using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Water by the ore: sealed with blocks from the bag before the ore is taken, as a player does — the water's cells round
    /// the block the miner's guard looks at (MineHazard: a box 3×3 wide, from a block under to two over) filled with soil or
    /// cobblestone (MineFiller), the source first, then from the top down; then the guard is asked again. The guard itself
    /// stays as it is: no fluid at the edge is what lets the dig go. «Брод» №28 (01.11): Велимир's cassiterite at y 65 lay
    /// under a cave's running water — `vein` left 11 blocks of it «mine: unsafe fluid boundary» and the tin stayed.
    /// Short of blocks, or too much water (more than SealMax cells round one block): told, and that block left for the dry
    /// ones (`vein` goes on with them).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const string FluidBoundary = "mine: unsafe fluid boundary";       // (MineHazard's own words)
        const string SealShort = "water by it:";
        const int SealMax = 10;         // cells of water round one ore block sealed at most
        const int SealRounds = 3;       // rounds of sealing while water comes on (a flow fed from beyond)

        /// <summary>The cells of water in the guard's box round t: the sources first, then the higher first.</summary>
        List<BlockPos> SealCells(BlockPos t)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var cells = new List<BlockPos>();
            for (int dx = -1; dx <= 1; dx++) for (int dz = -1; dz <= 1; dz++) for (int dy = -1; dy <= 2; dy++)
            {
                BlockPos q = t.AddCopy(dx, dy, dz);
                if (q.Equals(t)) continue;
                if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0) cells.Add(q);
            }
            cells.Sort((a, b) =>
            {
                bool sa = FluidSource(a), sb = FluidSource(b);
                if (sa != sb) return sa ? -1 : 1;
                return b.Y.CompareTo(a.Y);
            });
            return cells;
        }

        bool FluidSource(BlockPos q) => sapi.World.BlockAccessor.GetBlock(q, BlockLayersAccess.Fluid).LiquidLevel >= 7;

        int SealCount(BlockPos t) => SealCells(t).Count;

        // (the hands counted too, Rinse.cs CarriedSlots: a block put is taken into the right hand — the rest of its stack is there then)
        int FillersCarried()
        {
            int n = 0;
            foreach (ItemSlot s in CarriedSlots())
                if (s != null && !s.Empty && MineFiller(s.Itemstack)) n += s.StackSize;
            return n;
        }

        /// <summary>The filler to put: soil first, then cobblestone, then what else fills (rock, bricks) — the stone a goal may want last.</summary>
        string FillerCode()
        {
            string best = null;
            int rank = int.MaxValue;
            foreach (ItemSlot s in CarriedSlots())
            {
                if (s == null || s.Empty || !MineFiller(s.Itemstack)) continue;
                string c = s.Itemstack.Collectible.Code.Path;
                int r = c.StartsWith("soil-") ? 0 : c.StartsWith("cobblestone-") ? 1 : 2;
                if (r < rank) { rank = r; best = c; }
            }
            return best;
        }

        /// <summary>
        /// Seals the water round the ore block t. why[0]: why not (SealShort … short of blocks; too much water; a cell not
        /// sealed; water still coming), null when none is left round it. put[0]: blocks put.
        /// </summary>
        IEnumerable<object> SealFluid(BlockPos t, string[] why, int[] put)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int round = 0; round < SealRounds; round++)
            {
                List<BlockPos> cells = SealCells(t);
                if (cells.Count == 0) yield break;
                if (cells.Count > SealMax)
                {
                    why[0] = "too much water by it: " + cells.Count + " cells of it round the ore at " + P(t) + ", more than " + SealMax + " to seal";
                    yield break;
                }
                int have = FillersCarried();
                if (have < cells.Count)
                {
                    why[0] = SealShort + " " + cells.Count + " block(s) of soil or cobblestone in my bag seal it, I have " + have + " (at " + P(t) + ")";
                    yield break;
                }
                Progress("water by the ore at " + P(t) + ": sealing " + cells.Count + " cell(s) of it with blocks from my bag");
                foreach (BlockPos q in cells)
                {
                    if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id == 0) continue;     // (dried meanwhile: its source sealed)
                    if (!Free(q)) continue;                 // something in it besides the water: not a cell to fill
                    string code = FillerCode();
                    if (code == null)
                    {
                        why[0] = SealShort + " my blocks ran out after " + put[0] + " (at " + P(t) + ")";
                        yield break;
                    }
                    string err = null;
                    IEnumerator<object> place = PlaceSkill(new JObject { ["what"] = code, ["cells"] = new JArray((object)new JArray(q.X, q.Y, q.Z)) }).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!place.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            err = f.Message;
                            break;
                        }
                        yield return place.Current;
                    }
                    if (!FullCube(ba.GetBlock(q, BlockLayersAccess.Solid)))
                    {
                        why[0] = "could not seal the water at " + P(q) + (err != null ? ": " + Clip(err, 120) : "");
                        yield break;
                    }
                    // The block takes the water's cell, as a player's block put into water does.
                    if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0)
                    {
                        ba.SetBlock(0, q, BlockLayersAccess.Fluid);
                        ba.TriggerNeighbourBlockUpdate(q);
                    }
                    put[0]++;
                }
                yield return 1.0;           // what is left of the flow settles: cut off, it dries; fed from beyond, it comes on
            }
            if (SealCells(t).Count > 0)
                why[0] = "the water by the ore at " + P(t) + " keeps coming after " + put[0] + " block(s) sealed";
        }
    }
}
