using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Chiseling as a player does it: a chisel in the right hand and a hammer in the left, the block turned into a
    /// chiseled block of 16×16×16 voxels and carved tap by tap. Claude looks at the block first (look=true), plans the
    /// shape as boxes of voxels (remove=, add=) and the bot cuts them; each tap takes an aligned cube of 8, 4, 2 or 1
    /// voxels, the chisel's sizes, the biggest that fits the box. New shapes need no new code.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static bool IsChisel(ItemStack st) => st != null && st.Collectible is ItemChisel;

        static bool IsHammer(ItemStack st) => st != null && st.Collectible.Tool == EnumTool.Hammer;

        /// <summary>Boxes of voxels: [[x1,y1,z1,x2,y2,z2],...] (both corners included) or [[x,y,z],...] for single voxels, 0..15.</summary>
        static List<int[]> VoxelBoxes(JObject o, string name)
        {
            var list = new List<int[]>();
            var a = o[name] as JArray;
            if (a == null) return list;
            foreach (JToken t in a)
            {
                var c = t as JArray;
                if (c == null || (c.Count != 3 && c.Count != 6))
                    throw new TaskFail(name + "=[[x1,y1,z1,x2,y2,z2],...] in voxels 0..15, both corners included ([x,y,z] for one voxel)");
                int x1 = (int)c[0], y1 = (int)c[1], z1 = (int)c[2];
                int x2 = c.Count == 6 ? (int)c[3] : x1, y2 = c.Count == 6 ? (int)c[4] : y1, z2 = c.Count == 6 ? (int)c[5] : z1;
                var b = new[] { Math.Min(x1, x2), Math.Min(y1, y2), Math.Min(z1, z2), Math.Max(x1, x2), Math.Max(y1, y2), Math.Max(z1, z2) };
                foreach (int v in b)
                {
                    if (v < 0 || v > 15) throw new TaskFail(name + ": voxels go from 0 to 15 in each block (x to the east, y up, z to the south)");
                }
                list.Add(b);
            }
            return list;
        }

        /// <summary>
        /// The taps that clear (or fill) a box: aligned cubes of 8, 4, 2 and 1 voxels lying wholly inside it, the biggest
        /// first, each one only where it still changes something. Returns [x, y, z, size] per tap.
        /// </summary>
        static List<int[]> ChiselTaps(BoolArray16x16x16 voxels, int[] b, bool add, bool[,,] covered)
        {
            var taps = new List<int[]>();
            foreach (int size in new[] { 8, 4, 2, 1 })
            {
                for (int x = (b[0] + size - 1) / size * size; x + size - 1 <= b[3]; x += size)
                {
                    for (int y = (b[1] + size - 1) / size * size; y + size - 1 <= b[4]; y += size)
                    {
                        for (int z = (b[2] + size - 1) / size * size; z + size - 1 <= b[5]; z += size)
                        {
                            bool needed = false;
                            for (int dx = 0; dx < size && !needed; dx++)
                            {
                                for (int dy = 0; dy < size && !needed; dy++)
                                {
                                    for (int dz = 0; dz < size && !needed; dz++)
                                    {
                                        if (!covered[x + dx, y + dy, z + dz] && voxels[x + dx, y + dy, z + dz] != add) needed = true;
                                    }
                                }
                            }
                            if (!needed) continue;
                            for (int dx = 0; dx < size; dx++)
                            {
                                for (int dy = 0; dy < size; dy++)
                                {
                                    for (int dz = 0; dz < size; dz++) covered[x + dx, y + dy, z + dz] = true;
                                }
                            }
                            taps.Add(new[] { x, y, z, size });
                        }
                    }
                }
            }
            return taps;
        }

        /// <summary>
        /// What the block looks like voxel by voxel: layers from the top (y=15) down, rows z=0..15 (north to south), columns
        /// x=0..15 (west to east); a letter per material, '.' empty. Layers equal to the one above are folded together.
        /// </summary>
        string ChiselView(BlockPos pos)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block block = ba.GetBlock(pos);
            var be = ba.GetBlockEntity(pos) as BlockEntityMicroBlock;
            if (be == null || !(block is BlockMicroBlock))
            {
                if (block.Id == 0) return P(pos) + ": air";
                bool can = ItemChisel.IsChiselingAllowedFor(sapi, pos, block, null) && block.Resistance <= 100;
                return P(pos) + ": " + block.Code.ToShortString() + ", a whole block, not chiseled yet"
                    + (can ? "; the chisel can carve it (it becomes 16x16x16 voxels of " + block.Code.ToShortString() + ")"
                           : "; the game does not let it be chiseled (only plain full blocks: stone, wood, planks, bricks...)");
            }
            BoolArray16x16x16 voxels;
            byte[,,] mats;
            be.BeginEdit(out voxels, out mats);
            const string letters = "abcdefghijklmnopqrstuvwxyz";
            var sb = new StringBuilder();
            int filled = 0;
            var perMaterial = new int[be.BlockIds.Length];
            for (int x = 0; x < 16; x++)
            {
                for (int y = 0; y < 16; y++)
                {
                    for (int z = 0; z < 16; z++)
                    {
                        if (!voxels[x, y, z]) continue;
                        filled++;
                        if (mats[x, y, z] < perMaterial.Length) perMaterial[mats[x, y, z]]++;
                    }
                }
            }
            sb.Append(P(pos)).Append(": chiseled block, ").Append(filled).Append(" of 4096 voxels");
            if (!string.IsNullOrEmpty(be.BlockName)) sb.Append(", named \"").Append(be.BlockName).Append('"');
            sb.Append("; materials: ");
            for (int i = 0; i < be.BlockIds.Length; i++)
            {
                Block m = sapi.World.GetBlock(be.BlockIds[i]);
                sb.Append(i == 0 ? "" : ", ").Append(i < letters.Length ? letters[i] : '?').Append(' ')
                    .Append(m == null ? "?" : m.Code.ToShortString()).Append(" x").Append(perMaterial[i]);
            }
            sb.Append("\ncolumns x 0..15 west to east, rows z 0..15 north to south; '.' empty\n");
            string prev = null;
            int prevTop = -1;
            for (int y = 15; y >= -1; y--)
            {
                string layer = null;
                if (y >= 0)
                {
                    var l = new StringBuilder();
                    for (int z = 0; z < 16; z++)
                    {
                        l.Append("  ");
                        for (int x = 0; x < 16; x++) l.Append(voxels[x, y, z] ? (mats[x, y, z] < letters.Length ? letters[mats[x, y, z]] : '?') : '.');
                        l.Append('\n');
                    }
                    layer = l.ToString();
                }
                if (prev != null && layer == prev) continue;
                if (prev != null)
                {
                    sb.Append(prevTop == y + 1 ? "y=" + prevTop : "y=" + prevTop + ".." + (y + 1)).Append('\n').Append(prev);
                }
                prev = layer;
                prevTop = y;
            }
            return sb.ToString().TrimEnd();
        }

        /// <summary>
        /// chisel pos=x,y,z [remove=[[x1,y1,z1,x2,y2,z2],...]] [add=[[...]]] [material=code] [look=true]: carve a block.
        /// look=true only tells what the block is made of, voxel by voxel. The chisel and a hammer come from the bag,
        /// the ground or the chests within 16 m. Adding voxels takes a material the block already has (the first by default)
        /// and no more of it than the block was made of, as the game counts it.
        /// </summary>
        IEnumerable<object> ChiselSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d at = TargetOf(o, true);
            var pos = new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y), (int)Math.Floor(at.Z), 0);
            if ((bool?)o["look"] ?? false)
            {
                job.Status = ChiselView(pos);
                yield break;
            }
            List<int[]> remove = VoxelBoxes(o, "remove"), add = VoxelBoxes(o, "add");
            if (remove.Count == 0 && add.Count == 0) throw new TaskFail("what to carve? remove=[[x1,y1,z1,x2,y2,z2],...] and/or add=[[...]] in voxels 0..15; look=true shows the block");
            string forPlayer = ForPlayer(o);
            string blocked = WorkBlocked(pos, forPlayer);
            if (blocked != null) throw new TaskFail(blocked);
            Block block = ba.GetBlock(pos);
            if (block.Id == 0) throw new TaskFail("there is no block at " + P(pos) + " to carve");
            if (!(block is BlockChisel))
            {
                if (block is BlockMicroBlock || !ItemChisel.IsChiselingAllowedFor(sapi, pos, block, null))
                    throw new TaskFail(block.Code.ToShortString() + " at " + P(pos) + " cannot be chiseled (only plain full blocks: stone, wood, planks, bricks...)");
                if (block.Resistance > 100) throw new TaskFail(block.Code.ToShortString() + " is too strong to chisel");
            }
            // The tools, as a player holds them: the chisel in the right hand, the hammer in the left.
            if (bot.LeftHandItemSlot.Empty || !IsHammer(bot.LeftHandItemSlot.Itemstack))
            {
                foreach (object s in FetchTo("hammer", true, 16)) yield return s;
            }
            if (bot.RightHandItemSlot.Empty || !IsChisel(bot.RightHandItemSlot.Itemstack))
            {
                foreach (object s in FetchTo("chisel", false, 16)) yield return s;
            }
            if (bot.RightHandItemSlot.Empty || !IsChisel(bot.RightHandItemSlot.Itemstack)) throw new TaskFail("I have no chisel in my hand");
            if (bot.LeftHandItemSlot.Empty || !IsHammer(bot.LeftHandItemSlot.Itemstack)) throw new TaskFail("a chisel needs a hammer in the other hand, and I have none");
            foreach (object s in ReachFor(pos)) yield return s;
            var centre = new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5);
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(centre) > Reach) throw new TaskFail("cannot get within reach of " + P(pos));
            FaceTowards(centre);
            // A plain block becomes a chiseled one at the first tap, as the game does on a right click with the chisel.
            block = ba.GetBlock(pos);
            if (!(block is BlockChisel))
            {
                Block chiseled = sapi.World.GetBlock(new AssetLocation("game:chiseledblock"));
                if (chiseled == null) throw new TaskFail("the game has no chiseled block");
                ba.SetBlock(chiseled.BlockId, pos);
                var fresh = ba.GetBlockEntity(pos) as BlockEntityChisel;
                if (fresh == null) throw new TaskFail("could not turn " + block.Code.ToShortString() + " at " + P(pos) + " into a chiseled block");
                fresh.WasPlaced(block, null);
                fresh.MarkDirty(true);
                Progress("turned " + block.Code.ToShortString() + " at " + P(pos) + " into a chiseled block");
            }
            var be = ba.GetBlockEntity(pos) as BlockEntityChisel;
            if (be == null) throw new TaskFail("the chiseled block at " + P(pos) + " is gone");
            // The material to add: one the block already has.
            byte material = 0;
            if (o["material"] != null)
            {
                string want = ((string)o["material"]).Trim();
                int found = -1;
                for (int i = 0; i < be.BlockIds.Length && found < 0; i++)
                {
                    Block m = sapi.World.GetBlock(be.BlockIds[i]);
                    if (m != null && (m.Code.ToShortString() == want || m.Code.Path.Contains(want))) found = i;
                }
                if (found < 0) throw new TaskFail("the block at " + P(pos) + " has no " + want + " in it to add voxels of (look=true lists its materials)");
                material = (byte)found;
            }
            int removed = 0, added = 0, taps = 0;
            string stopped = null;
            PlayAnim("chiselhit");
            try
            {
                foreach (bool adding in new[] { false, true })
                {
                    foreach (int[] box in adding ? add : remove)
                    {
                        if (stopped != null) break;
                        be = ba.GetBlockEntity(pos) as BlockEntityChisel;
                        if (be == null)
                        {
                            stopped = "the block is gone";
                            break;
                        }
                        BoolArray16x16x16 voxels;
                        byte[,,] mats;
                        be.BeginEdit(out voxels, out mats);
                        foreach (int[] tap in ChiselTaps(voxels, box, adding, new bool[16, 16, 16]))
                        {
                            if (bot.RightHandItemSlot.Empty || !IsChisel(bot.RightHandItemSlot.Itemstack))
                            {
                                stopped = "my chisel broke";
                                break;
                            }
                            int size = tap[3];
                            be.BeginEdit(out voxels, out mats);
                            int before = 0;
                            for (int dx = 0; dx < size; dx++)
                            {
                                for (int dy = 0; dy < size; dy++)
                                {
                                    for (int dz = 0; dz < size; dz++)
                                    {
                                        if (voxels[tap[0] + dx, tap[1] + dy, tap[2] + dz] && (!adding || mats[tap[0] + dx, tap[1] + dy, tap[2] + dz] == material)) before++;
                                    }
                                }
                            }
                            if (adding && be.AvailMaterialQuantities != null && material < be.AvailMaterialQuantities.Length)
                            {
                                // No more of a material than the block was made of, as the game counts it.
                                int have = 0;
                                for (int x = 0; x < 16; x++)
                                {
                                    for (int y = 0; y < 16; y++)
                                    {
                                        for (int z = 0; z < 16; z++)
                                        {
                                            if (voxels[x, y, z] && mats[x, y, z] == material) have++;
                                        }
                                    }
                                }
                                if (have + size * size * size - before > be.AvailMaterialQuantities[material])
                                {
                                    stopped = "out of material: the block holds no more voxels of it than it was made of";
                                    break;
                                }
                            }
                            FaceTowards(new Vec3d(pos.X + (tap[0] + size / 2.0) / 16, pos.Y + (tap[1] + size / 2.0) / 16, pos.Z + (tap[2] + size / 2.0) / 16));
                            if (!be.SetVoxel(new Vec3i(tap[0], tap[1], tap[2]), adding, material, size)) continue;
                            taps++;
                            if (adding) added += size * size * size - before;
                            else removed += before;
                            var spot = new Vec3d(pos.X + (tap[0] + size / 2.0) / 16, pos.Y + (tap[1] + size / 2.0) / 16, pos.Z + (tap[2] + size / 2.0) / 16);
                            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/player/knap" + (sapi.World.Rand.Next(2) + 1)), spot.X, spot.Y, spot.Z, null, true, 12, 1);
                            if (!adding) sapi.World.SpawnCubeParticles(pos, spot, 0.15f + size * 0.03f, 2 + size, 0.4f);
                            be.RegenSelectionBoxes(sapi.World, null);
                            be.MarkDirty(true);
                            if (sapi.World.Rand.Next(3) == 0)
                            {
                                ItemSlot hand = bot.RightHandItemSlot;
                                hand.Itemstack.Collectible.DamageItem(sapi.World, bot, hand, 1);
                                hand.MarkDirty();
                                SyncGear();
                                if (hand.Empty) Progress("my chisel broke");
                            }
                            if (taps % 10 == 0) Progress("carving " + P(pos) + ": " + taps + " taps, " + removed + " voxels off" + (added > 0 ? ", " + added + " on" : ""));
                            yield return 0.3;
                            be = ba.GetBlockEntity(pos) as BlockEntityChisel;
                            if (be == null)
                            {
                                stopped = "the block is gone";
                                break;
                            }
                        }
                    }
                }
            }
            finally
            {
                StopAnim("chiselhit");
            }
            // Nothing left of it: the game clears the place, as it does when the last voxel goes.
            be = ba.GetBlockEntity(pos) as BlockEntityChisel;
            if (be != null)
            {
                BoolArray16x16x16 left;
                byte[,,] leftMats;
                be.BeginEdit(out left, out leftMats);
                bool any = false;
                for (int x = 0; x < 16 && !any; x++)
                {
                    for (int y = 0; y < 16 && !any; y++)
                    {
                        for (int z = 0; z < 16 && !any; z++) any = left[x, y, z];
                    }
                }
                if (!any) ba.SetBlock(0, pos);
            }
            SaveBag();
            if (taps == 0 && stopped != null) throw new TaskFail(stopped);
            job.Status = (taps == 0 ? "nothing to carve: the block is already so" : "carved " + P(pos) + " in " + taps + " taps: " + removed + " voxels off" + (added > 0 ? ", " + added + " on" : ""))
                + (stopped != null ? " (stopped: " + stopped + ")" : "") + "; " + CarriedText();
        }
    }
}
