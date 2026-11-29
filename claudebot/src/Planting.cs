using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Planting tree seeds the way a player does (shift + right click on soil, ItemTreeSeed): a free sapling on
    /// fertile ground under open sky, with room between the young trees. The sapling grows into a tree by itself.
    /// A reed's root the same way (ItemCattailRoot: shift + right click): a cut reed of its kind on fertile ground by
    /// water, which grows back whole in some days (19.10: the reeds round Смоляной Бор dug out, the plant
    /// is gone with its root, and nobody planted any back — «часть корней сажать обратно у воды»).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation DirtSound = new AssetLocation("game:sounds/block/dirt1");

        /// <summary>The sapling a tree seed grows from (sapling-oak-free for treeseed-oak), or null for anything else.</summary>
        Block SaplingOf(ItemStack seed)
        {
            if (seed == null || seed.Collectible.Code == null) return null;
            string path = seed.Collectible.Code.Path;
            // A root sets the cut reed of its kind, as ItemCattailRoot does («land, harvested»: it grows back whole).
            string reed = path == "tuleroot" ? "tule" : path == "papyrusroot" ? "papyrus" : path == "cattailroot" ? "coopersreed" : null;
            if (reed != null) return sapi.World.GetBlock(new AssetLocation("game", "tallplant-" + reed + "-land-harvested-free"));
            if (seed.Block != null && path.StartsWith("sapling-")) return Bare(seed.Block);      // one dug in winter: sapling-pine-snow
            if (!path.StartsWith("treeseed-")) return null;
            return sapi.World.GetBlock(new AssetLocation(seed.Collectible.Code.Domain, "sapling-" + seed.Collectible.LastCodePart() + "-free"));
        }

        /// <summary>Fertile ground (not a garden bed), nothing in the way, open sky above, and the bot may dig here.</summary>
        bool GoodForSapling(BlockPos cell, Block sap, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block soil = ba.GetBlock(cell.DownCopy(), BlockLayersAccess.Solid);
            if (soil.Fertility <= 0 || soil.Code == null || soil.Code.Path.StartsWith("farmland")) return false;
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            if (at.Id != 0 && !IsClearablePlant(at) && !at.IsReplacableBy(sap)) return false;
            bool reed = sap is Vintagestory.GameContent.BlockReeds;
            // A reed's root takes in shallow water too, as wild reeds stand (e13, 12.11): the game asks only for fertile
            // ground under the cell (BlockRequireFertileGround.CanPlantStay) and sets the reed in the solid layer, the
            // water staying round it. One block of water over the bed at most (reedpapyrus.json maxWaterDepth 1).
            Block fluid = ba.GetBlock(cell, BlockLayersAccess.Fluid);
            if (fluid.Id != 0 && !(reed && ShallowWater(cell))) return false;
            // No water wanted: the game asks a reed's root for fertile ground only (ItemCattailRoot → BlockReeds.TryPlaceBlock →
            // CanPlantStay: the block below has Fertility > 0), and the cut reed grows whole again by itself at 2 °C or more
            // (16.11: «садить в воде его не обязательно, он растёт где угодно»; docs/game-facts.md). Wild ones stand
            // by water, a planted bed need not.
            var up = cell.Copy();
            for (int i = 1; i <= (reed ? 2 : 4); i++)    // room to grow: no roof, no crown right above
            {
                up.Y = cell.Y + i;
                Block b = ba.GetBlock(up, BlockLayersAccess.Solid);
                if (b.Id != 0 && !b.IsReplacableBy(sap)) return false;
            }
            if (NearFire(cell) != null) return false;
            return WorkBlocked(cell, forPlayer) == null;
        }

        /// <summary>Water (not ice) in the cell, none above it: the cell is the one block of water over the bed.</summary>
        bool ShallowWater(BlockPos cell)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block f = ba.GetBlock(cell, BlockLayersAccess.Fluid);
            if (f.Id == 0 || f.Code == null || !f.Code.Path.StartsWith("water")) return false;
            return ba.GetBlock(cell.UpCopy(), BlockLayersAccess.Fluid).Id == 0;
        }

        /// <summary>Water (the fluid layer) within r blocks round a cell, at its level or the one below.</summary>
        bool WaterNear(BlockPos cell, int r)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var q = new BlockPos(0, 0, 0, 0);
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                    for (int dy = -1; dy <= 0; dy++)
                    {
                        q.Set(cell.X + dx, cell.Y + dy, cell.Z + dz);
                        Block f = ba.GetBlock(q, BlockLayersAccess.Fluid);
                        if (f.Id != 0 && f.Code != null && f.Code.Path.StartsWith("water")) return true;
                    }
            return false;
        }

        /// <summary>A fire within 4 blocks of a cell (a firepit, a pit kiln, a charcoal pit), or null: no tree grows there.
        /// 11.10 a pine sapling 1.5 blocks from the village's kitchen fire grew into a tree, and its crown hid the fire from
        /// the cook (Cooking.cs GroundUnderCrowns); a tree by a fire is no good for either.</summary>
        BlockPos NearFire(BlockPos cell)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var q = new BlockPos(0, 0, 0, 0);
            for (int dx = -4; dx <= 4; dx++)
                for (int dz = -4; dz <= 4; dz++)
                    for (int dy = -2; dy <= 2; dy++)
                    {
                        q.Set(cell.X + dx, cell.Y + dy, cell.Z + dz);
                        Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                        if (b is Vintagestory.GameContent.BlockFirepit ||
                            (b.Code != null && (b.Code.Path.StartsWith("pitkiln") || b.Code.Path.StartsWith("charcoalpit"))))
                            return q.Copy();
                    }
            return null;
        }

        /// <summary>No trunk, sapling or seed planted just now closer than gap blocks along x and z.</summary>
        bool RoomForTree(BlockPos cell, int gap, List<BlockPos> planted)
        {
            foreach (BlockPos p in planted)
            {
                if (Math.Max(Math.Abs(p.X - cell.X), Math.Abs(p.Z - cell.Z)) < gap) return false;
            }
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var q = new BlockPos(0, 0, 0, 0);
            for (int dx = 1 - gap; dx < gap; dx++)
            {
                for (int dz = 1 - gap; dz < gap; dz++)
                {
                    for (int dy = -2; dy <= 3; dy++)
                    {
                        q.Set(cell.X + dx, cell.Y + dy, cell.Z + dz);
                        Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                        if (b.Id != 0 && (IsTreeWood(b) || (b.Code != null && b.Code.Path.StartsWith("sapling")))) return false;
                    }
                }
            }
            return true;
        }

        /// <summary>
        /// Plants tree seeds (what=treeseed-oak, or any tree seeds) around a point or where the bot stands, up to n,
        /// at least gap blocks apart, walking from each hole to the nearest next one. With cells=[[x,z],...] (a plan
        /// Claude made: a grove, an avenue, an arc round the base) one tree near each point in turn, within r (1).
        /// </summary>
        IEnumerable<object> PlantSkill(JObject o)
        {
            if (o["pot"] != null)
            {
                foreach (object step in PlantContainerSkill(o)) yield return step;
                yield break;
            }
            string what = What(o, "treeseed");
            System.Func<ItemStack, bool> named = Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && SaplingOf(st) != null;
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) Unequip();
            if (BagFind(match) < 0) throw new TaskFail("I have no " + what + " to plant (" + CarriedText() + ")");
            bool roots = SaplingOf(bag[BagFind(match)].Itemstack) is Vintagestory.GameContent.BlockReeds;
            string tried = CodeOf(bag[BagFind(match)]);      // what the body set out to plant: named in a refusal
            string ground = roots ? "no fertile ground (soil, mud gravel: a block with fertility) with open air above it"
                                  : "no free fertile ground with open sky";
            int gap = Math.Max(1, Math.Min(8, (int?)o["gap"] ?? (roots ? 1 : 3)));     // reeds grow side by side
            string forPlayer = ForPlayer(o);
            var planted = new List<BlockPos>();
            var got = new Dictionary<string, int>();
            var why = new string[1];
            var points = o["cells"] as JArray;
            if (points != null)
            {
                int pr = Math.Min(4, (int?)o["r"] ?? 1);
                int missed = 0;
                foreach (JToken t in points)
                {
                    var c = t as JArray;
                    if (c == null || c.Count < 2) throw new TaskFail("cells=[[x,z],...] or [[x,y,z],...]");
                    if (BagFind(match) < 0) break;
                    int before = planted.Count;
                    var at = new Vec3d((double)c[0], 0, (double)c[c.Count - 1]);
                    foreach (object s in PlantArea(at, pr, gap, 1, match, forPlayer, planted, got, why)) yield return s;
                    if (planted.Count == before) missed++;
                    else if (planted.Count % 5 == 0) Progress("planted " + planted.Count + " of " + points.Count);
                }
                if (planted.Count == 0) throw new TaskFail("planted nothing (" + tried + "): " + (why[0] ?? ground + " near those points"));
                string at2 = roots ? "; reeds at " + string.Join(", ", planted.ConvertAll(c => P(c)).ToArray()) : "";
                job.Status = "planted " + Summary(got) + " of " + points.Count + " planned"
                    + (missed > 0 ? "; " + missed + " points had no room" + (why[0] != null ? " (" + why[0] + ")" : "") : "") + at2 + "; " + CarriedText();
                yield break;
            }
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int r = Math.Min(16, (int?)o["r"] ?? 6);
            int n = (int?)o["n"] ?? 9999;
            foreach (object s in PlantArea(center, r, gap, n, match, forPlayer, planted, got, why)) yield return s;
            if (planted.Count == 0) throw new TaskFail("planted nothing (" + tried + "): " + (why[0] ?? ground
                + " within " + r + " m of " + P(center) + " (gap " + gap + ")"));
            string left = planted.Count < n && BagFind(match) >= 0 ? "; no more room here (gap " + gap + ")" : "";
            // Where the reeds went: a cut reed is what a digging for roots takes, so the village leaves these to grow back.
            string where = roots ? "; reeds at " + string.Join(", ", planted.ConvertAll(c => P(c)).ToArray()) : "";
            job.Status = "planted " + Summary(got) + " around " + P(center) + left + where + "; " + CarriedText();
        }

        /// <summary>Plants up to n seeds on good ground within r of a point; why[0] keeps the last reason a hole was given up.</summary>
        IEnumerable<object> PlantArea(Vec3d center, int r, int gap, int n, System.Func<ItemStack, bool> match, string forPlayer,
            List<BlockPos> planted, Dictionary<string, int> got, string[] why)
        {
            var cells = new List<BlockPos>();
            int cx = (int)Math.Floor(center.X), cz = (int)Math.Floor(center.Z);
            int first = BagFind(match);
            bool reeds = first >= 0 && SaplingOf(bag[first].Itemstack) is Vintagestory.GameContent.BlockReeds;
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    if (dx * dx + dz * dz > r * r) continue;
                    int gy;
                    char k = Classify(cx + dx, cz + dz, out gy);
                    // Water: a root goes into the water cell itself, over the bed (GoodForSapling checks it is shallow).
                    if (reeds && k == '~' && gy > 0) { cells.Add(new BlockPos(cx + dx, gy, cz + dz, 0)); continue; }
                    if (gy <= 0 || k == 'T' || k == '~' || k == 'L') continue;
                    cells.Add(new BlockPos(cx + dx, gy + 1, cz + dz, 0));
                }
            }
            int start = planted.Count;
            while (planted.Count - start < n)
            {
                int bi = BagFind(match);
                if (bi < 0) break;
                Block sap = SaplingOf(bag[bi].Itemstack);
                if (sap == null) break;
                // The nearest good hole from where the bot stands, as a player walks along the rows.
                Vec3d me = bot.ServerPos.XYZ;
                cells.Sort((a, b) => (Sq(a.X + 0.5 - me.X) + Sq(a.Z + 0.5 - me.Z)).CompareTo(Sq(b.X + 0.5 - me.X) + Sq(b.Z + 0.5 - me.Z)));
                BlockPos hole = null;
                for (int i = 0; i < cells.Count; i++)
                {
                    BlockPos c = cells[i];
                    if (Occupied(c)) continue;
                    if (!GoodForSapling(c, sap, forPlayer) || !RoomForTree(c, gap, planted))
                    {
                        cells.RemoveAt(i);
                        i--;
                        continue;
                    }
                    hole = c;
                    cells.RemoveAt(i);
                    break;
                }
                if (hole == null) yield break;
                string fail = null;
                IEnumerator<object> walk = ReachFor(hole).GetEnumerator();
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
                if (fail != null)
                {
                    why[0] = fail;
                    continue;
                }
                FaceTowards(new Vec3d(hole.X + 0.5, hole.Y, hole.Z + 0.5));
                bot.ServerControls.Sneak = true;            // crouch and plant, as with shift + right click
                PlayAnim("interactstatic");
                yield return 0.5;
                StopAnim("interactstatic");
                string code = CodeOf(bag[bi]);
                string whyNot = PlantOne(hole, match);
                bot.ServerControls.Sneak = false;
                if (whyNot != null)
                {
                    why[0] = whyNot;
                    Progress("not at " + P(hole) + ": " + whyNot);
                    continue;
                }
                planted.Add(hole);
                int c0;
                got.TryGetValue(code, out c0);
                got[code] = c0 + 1;
                yield return 0.3;
            }
        }

        /// <summary>Plants one seed from the bag in a hole; null when done, else why not.</summary>
        string PlantOne(BlockPos cell, System.Func<ItemStack, bool> match)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int bi = BagFind(match);
            if (bi < 0) return "no seeds left";
            ItemStack seed = bag[bi].Itemstack;
            Block sap = SaplingOf(seed);
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            if (at.Id != 0 && IsClearablePlant(at)) ba.BreakBlock(cell, null);       // pull the grass out of the way first
            var sel = new BlockSelection { Position = cell.Copy(), Face = BlockFacing.UP, HitPosition = new Vec3d(0.5, 0, 0.5) };
            string fail = "";
            if (!sap.TryPlaceBlock(sapi.World, null, seed, sel, ref fail)) return "the seed does not take here (" + fail + ")";
            sapi.World.PlaySoundAt(DirtSound, cell.X + 0.5, cell.Y, cell.Z + 0.5, null);
            bag[bi].TakeOut(1);
            bag[bi].MarkDirty();
            SaveBag();
            return null;
        }
    }
}
