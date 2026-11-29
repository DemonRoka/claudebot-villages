using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The kitchen garden: picking what is ripe and sowing the empty beds as a careful farmer rotates crops. Every crop
    /// draws on one soil nutrient (N, P or K); a bed sown with the crop whose nutrient it has most of grows fastest, and
    /// the nutrients the last crop took come back meanwhile. Beds are farmland; a crop is ripe at its last growth stage.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation PlantSound = new AssetLocation("game:sounds/block/plant");
        static readonly string[] NutrientNames = { "N", "P", "K" };

        class Bed
        {
            public BlockPos Pos;                // the farmland
            public BlockEntityFarmland Be;
            public Block Crop;                  // what grows on it, or null
            public bool Dead;                   // a crop killed by frost, heat or hunger stands on it (deadcrop)
            public bool Weeds;                  // wild grass or weeds grew on the bare bed (no seed goes in until pulled)
            public int Stage, Stages;
        }

        /// <summary>The farmland around a point (or in an area), with what grows on each bed.</summary>
        List<Bed> BedsAround(Vec3d center, int r, int[] area)
        {
            var beds = new List<Bed>();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d c = area == null ? center : new Vec3d((area[0] + area[2]) / 2.0 + 0.5, center.Y, (area[1] + area[3]) / 2.0 + 0.5);
            int rr = area == null ? r : Math.Max(Math.Abs(area[2] - area[0]), Math.Abs(area[3] - area[1])) / 2 + 1;
            // An area is found at any height near the bot's (from the cellar stairs the beds are 6 below, 10.10).
            foreach (BlockPos p in FindBlocks(c, rr, area == null ? 4 : 12, b => b is BlockFarmland, 1200))
            {
                if (area != null && (p.X < Math.Min(area[0], area[2]) || p.X > Math.Max(area[0], area[2])
                    || p.Z < Math.Min(area[1], area[3]) || p.Z > Math.Max(area[1], area[3]))) continue;
                var be = ba.GetBlockEntity(p) as BlockEntityFarmland;
                if (be == null) continue;
                var bed = new Bed { Pos = p, Be = be };
                Block up = ba.GetBlock(p.UpCopy());
                if (up != null && up.CropProps != null)
                {
                    bed.Crop = up;
                    bed.Stage = be.GetCropStage(up);
                    bed.Stages = up.CropProps.GrowthStages;
                }
                else if (up is BlockDeadCrop) bed.Dead = true;
                else if (IsWeed(up)) bed.Weeds = true;
                beds.Add(bed);
            }
            return beds;
        }

        /// <summary>
        /// The garden the beds belong to: every bed joined to them, row to row over a path a block wide, within maxR of the
        /// centre (at most 1500 beds), as [x1, z1, x2, z2]; null when it is no bigger than the beds already found.
        /// </summary>
        int[] FieldOf(List<Bed> seed, Vec3d centre, int maxR)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var seen = new HashSet<long>();
            var queue = new Queue<BlockPos>();
            foreach (Bed b in seed) if (seen.Add(Key(b.Pos))) queue.Enqueue(b.Pos);
            int x1 = int.MaxValue, z1 = int.MaxValue, x2 = int.MinValue, z2 = int.MinValue;
            while (queue.Count > 0 && seen.Count < 1500)
            {
                BlockPos p = queue.Dequeue();
                x1 = Math.Min(x1, p.X); z1 = Math.Min(z1, p.Z); x2 = Math.Max(x2, p.X); z2 = Math.Max(z2, p.Z);
                for (int dx = -2; dx <= 2; dx++)
                    for (int dz = -2; dz <= 2; dz++)
                        for (int dy = -1; dy <= 1; dy++)
                        {
                            if (dx == 0 && dz == 0 && dy == 0) continue;
                            var q = new BlockPos(p.X + dx, p.Y + dy, p.Z + dz, 0);
                            if (Sq(q.X + 0.5 - centre.X) + Sq(q.Z + 0.5 - centre.Z) > maxR * maxR || seen.Contains(Key(q))) continue;
                            if (!(ba.GetBlock(q) is BlockFarmland)) continue;
                            seen.Add(Key(q));
                            queue.Enqueue(q);
                        }
            }
            return seen.Count <= seed.Count ? null : new[] { x1, z1, x2, z2 };
        }

        /// <summary>Wild growth on a bed, as farmweeds.WEEDS: grass (also the stubble a scythe leaves, tallgrass-eaten),
        /// ferns, horsetail. 17.10 e156: Аве mowed the beds' grass with the scythe, the eaten stubble stayed on them, and
        /// the look counted those beds as plain empty — the player: «нужно было её уничтожить полностью».</summary>
        static bool IsWeed(Block b)
        {
            if (b == null || b.Code == null) return false;
            string p = b.Code.Path;
            return p.StartsWith("tallgrass-") || p.StartsWith("frostedtallgrass-") || p.StartsWith("fern-") || p.StartsWith("flower-horsetail-");
        }

        static string CropName(Block crop) => crop.Code.Path.StartsWith("crop-") ? crop.Code.Path.Split('-')[1] : crop.Code.Path;

        static string Nutrients(BlockEntityFarmland be)
        {
            float[] n = be.Nutrients;
            return "N " + Math.Round(n[0]) + " P " + Math.Round(n[1]) + " K " + Math.Round(n[2]);
        }

        static int[] AreaArg(JObject o)
        {
            var a = o["area"] as JArray;
            if (a == null || a.Count < 4) return null;
            return new[] { (int)a[0], (int)a[1], (int)a[2], (int)a[3] };
        }

        /// <summary>A walking order for spots: the nearest first, then always the nearest to the last one.</summary>
        static List<BlockPos> Rounds(List<BlockPos> spots, Vec3d from)
        {
            var left = new List<BlockPos>(spots);
            var order = new List<BlockPos>();
            Vec3d at = from;
            while (left.Count > 0)
            {
                int best = 0;
                double bd = double.MaxValue;
                for (int i = 0; i < left.Count; i++)
                {
                    double d = Sq(left[i].X + 0.5 - at.X) + Sq(left[i].Z + 0.5 - at.Z);
                    if (d < bd) { bd = d; best = i; }
                }
                order.Add(left[best]);
                at = new Vec3d(left[best].X + 0.5, left[best].Y, left[best].Z + 0.5);
                left.RemoveAt(best);
            }
            return order;
        }

        /// <summary>
        /// harvest [what=cabbage] [x= z= | pos= | area=x1,z1,x2,z2] [r=8] [look=true]: picks the ripe crops around
        /// (breaks them as a player does) and gathers what falls. look=true tells what grows there and how far along,
        /// and how many bare beds grass overgrew; weeds=true pulls that grass off the beds too (by hand, as a player breaks it).
        /// </summary>
        IEnumerable<object> HarvestSkill(JObject o)
        {
            bool look = (bool?)o["look"] ?? false;
            int r = Math.Min(24, (int?)o["r"] ?? 8);
            int[] area = AreaArg(o);
            bool allCrops = (bool?)o["all"] ?? false;
            bool pullWeeds = (bool?)o["weeds"] ?? false;
            if (allCrops && area == null) throw new TaskFail("harvest all requires an explicit farmland area");
            string what = (string)o["what"] ?? (string)o["text"];
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            string forPlayer = ForPlayer(o);
            List<Bed> beds = BedsAround(center, r, area);
            // No place given: the whole garden the beds round about belong to, as a gardener walks its rows (19.10 e303:
            // Аве's «harvest» looked at the 4 beds within 8 m — «0 ripe» — and half the garden stood ripe).
            if (area == null && o["r"] == null && o["x"] == null && o["pos"] == null && o["player"] == null && beds.Count > 0)
            {
                int[] field = FieldOf(beds, center, 40);
                if (field != null) beds = BedsAround(center, r, field);
            }
            if (o["fieldY"] != null) beds.RemoveAll(b => b.Pos.Y != (int)o["fieldY"]);
            if (beds.Count == 0) throw new TaskFail("no farmland " + (area != null ? "in that area" : "within " + r + " m"));
            var ripe = new List<BlockPos>();
            var growing = new Dictionary<string, int[]>();      // crop -> [beds, sum of stages, stages]
            int empty = 0, dead = 0, weedy = 0;
            bool clearDead = what == null && ((bool?)o["dead"] ?? true);
            foreach (Bed b in beds)
            {
                // What frost killed is cleared off the bed as a gardener does (it is no use, and spring wants the beds bare).
                if (b.Dead) { dead++; if (clearDead) ripe.Add(b.Pos.UpCopy()); continue; }
                if (b.Crop == null)
                {
                    empty++;
                    if (b.Weeds) { weedy++; if (pullWeeds) ripe.Add(b.Pos.UpCopy()); }
                    continue;
                }
                string name = CropName(b.Crop);
                if (b.Stage >= b.Stages)
                {
                    if (what == null || name.Contains(what) || b.Crop.Code.Path.Contains(what)) ripe.Add(b.Pos.UpCopy());
                    continue;
                }
                int[] g;
                if (!growing.TryGetValue(name, out g)) growing[name] = g = new int[3];
                g[0]++;
                g[1] += b.Stage;
                g[2] = b.Stages;
            }
            var sb = new StringBuilder();
            int ripeOnly = ripe.Count - (clearDead ? dead : 0) - (pullWeeds ? weedy : 0);
            sb.Append(beds.Count).Append(" beds: ").Append(ripeOnly).Append(" ripe");
            if (ripeOnly > 0)
            {
                var kinds = new Dictionary<string, int>();
                IBlockAccessor ba0 = sapi.World.BlockAccessor;
                foreach (BlockPos p in ripe)
                {
                    if (ba0.GetBlock(p) is BlockDeadCrop || IsWeed(ba0.GetBlock(p))) continue;
                    string k = CropName(ba0.GetBlock(p));
                    int n;
                    kinds.TryGetValue(k, out n);
                    kinds[k] = n + 1;
                }
                var parts = new List<string>();
                foreach (var kv in kinds) parts.Add(kv.Key + " x" + kv.Value);
                sb.Append(" (").Append(string.Join(", ", parts.ToArray())).Append(')');
            }
            foreach (var kv in growing)
            {
                sb.Append("; ").Append(kv.Key).Append(" x").Append(kv.Value[0]).Append(" growing, stage ")
                  .Append(N((double)kv.Value[1] / kv.Value[0])).Append(" of ").Append(kv.Value[2]);
            }
            sb.Append("; ").Append(empty).Append(" empty");
            if (weedy > 0) sb.Append(" (").Append(weedy).Append(" of them overgrown with grass or weeds: no seed goes in; harvest weeds=true pulls it)");
            if (dead > 0) sb.Append("; ").Append(dead).Append(" dead (killed by frost or heat)");
            if (look)
            {
                job.Status = sb.ToString();
                yield break;
            }
            // Explicit end-of-season clearing, still only crops rooted in farmland.
            // Drops come from the game, including its immature-seed drop rules.
            if (allCrops) foreach (Bed b in beds)
                if (b.Crop != null && !b.Dead && b.Stage < b.Stages &&
                    (what == null || CropName(b.Crop).Contains(what) || b.Crop.Code.Path.Contains(what)))
                    ripe.Add(b.Pos.UpCopy());
            if (ripe.Count == 0) throw new TaskFail("nothing ripe" + (dead > 0 ? " or dead to clear" : "") + (pullWeeds ? " or overgrown" : "") + ": " + sb);
            Dictionary<string, int> before = Carried();
            double mx = 0, my = 0, mz = 0;
            foreach (BlockPos p in ripe) { mx += p.X; my += p.Y; mz += p.Z; }
            var mid = new Vec3d(mx / ripe.Count + 0.5, my / ripe.Count + 0.5, mz / ripe.Count + 0.5);
            int span = 4;
            foreach (BlockPos p in ripe) span = Math.Max(span, (int)Math.Ceiling(Math.Sqrt(Sq(p.X + 0.5 - mid.X) + Sq(p.Z + 0.5 - mid.Z))) + 4);
            HashSet<long> lying = LyingAround(mid, span);
            int picked = 0, cleared = 0, weeded = 0;
            var notes = new List<string>();
            string stopped = null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockPos p in Rounds(ripe, bot.ServerPos.XYZ))
            {
                Block bl = ba.GetBlock(p);
                bool wasDead = bl is BlockDeadCrop;
                bool wasWeed = pullWeeds && IsWeed(bl);
                if (bl == null || (bl.CropProps == null && !wasDead && !wasWeed)) continue;            // picked meanwhile
                string why = WorkBlocked(p, forPlayer);
                if (why != null) { if (notes.Count < 3 && !notes.Contains(why)) notes.Add(why); continue; }
                var outcome = new string[2];
                foreach (object s in DigBlock(p, outcome)) yield return s;
                if (outcome[1] != null) { stopped = outcome[1]; break; }
                Block now = ba.GetBlock(p);
                if (now.CropProps == null && !(now is BlockDeadCrop) && !IsWeed(now))
                {
                    if (wasDead) cleared++;
                    else if (wasWeed) weeded++;
                    else picked++;
                    if ((picked + cleared + weeded) % 5 == 0) Progress("picked " + picked + ", cleared " + cleared + " dead, weeded " + weeded + ", of " + ripe.Count);
                }
                else if (outcome[0] != null && notes.Count < 3 && !notes.Contains(outcome[0])) notes.Add(outcome[0]);
            }
            if (picked + cleared + weeded > 0)
            {
                var swept = new string[2];
                foreach (object s in SweepUp(lying, mid, span, swept)) yield return s;
                if (swept[1] != null && stopped == null) stopped = swept[1];
            }
            if (picked + cleared + weeded == 0) throw new TaskFail("picked nothing" + (stopped != null ? ": " + stopped : "") + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : ""));
            job.Status = "picked " + picked + (allCrops ? " crops (including immature)" : " ripe") + (cleared > 0 ? ", cleared " + cleared + " dead" : "") + (weeded > 0 ? ", weeded " + weeded + " overgrown beds" : "") + " of " + ripe.Count + (stopped != null ? " (stopped: " + stopped + ")" : "")
                + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : "") + "; got " + Gained(before) + "; " + CarriedText();
        }

        /// <summary>What a seed grows into (crop-TYPE-1), or null for seeds that are not sown on farmland.</summary>
        Block CropOf(ItemStack seed)
        {
            if (seed == null || !(seed.Collectible is ItemPlantableSeed)) return null;
            string type = seed.Collectible.Variant["type"];
            if (type == null || type == "bellpepper") return null;
            Block crop = sapi.World.GetBlock(seed.Collectible.CodeWithPath("crop-" + type + "-1"));
            return crop == null || crop.CropProps == null ? null : crop;
        }

        /// <summary>How fast a crop grows by the level of its nutrient in the bed (the game's steps; moisture aside).</summary>
        static float NutrientRate(float level) => level > 75 ? 1.1f : level > 50 ? 1f : level > 35 ? 0.9f : level > 20 ? 0.6f : level > 5 ? 0.3f : 0.1f;

        /// <summary>Seeds of one kind: in the bag (Pos null) or in a store.</summary>
        class SeedLot
        {
            public string Code;
            public Block Crop;
            public BlockPos Pos;
            public int Count, Planned;
            public int Nutrient => (int)Crop.CropProps.RequiredNutrient;
        }

        string[] cropNamesByNutrient;

        /// <summary>The crops sown in beds that draw on a nutrient (for "the bed wants …").</summary>
        string CropsNeeding(int nutrient)
        {
            if (cropNamesByNutrient == null)
            {
                var lists = new[] { new List<string>(), new List<string>(), new List<string>() };
                foreach (Item it in sapi.World.SearchItems(new AssetLocation("game:seeds-*")))
                {
                    if (it == null || it.Code == null) continue;
                    Block crop = CropOf(new ItemStack(it));
                    if (crop == null || NotInBeds(crop)) continue;
                    var l = lists[(int)crop.CropProps.RequiredNutrient];
                    string name = CropName(crop);
                    if (!l.Contains(name)) l.Add(name);
                }
                cropNamesByNutrient = new string[3];
                for (int i = 0; i < 3; i++) cropNamesByNutrient[i] = string.Join(", ", lists[i].ToArray());
            }
            return cropNamesByNutrient[nutrient];
        }

        /// <summary>Crops kept out of the beds unless named: pumpkins spread vines and grow badly among others, rice wants water.</summary>
        static bool NotInBeds(Block crop)
        {
            string n = CropName(crop);
            return n == "pumpkin" || n == "rice";
        }

        /// <summary>
        /// The seeds that suit a bed: of those there are (the bag first, then the stores), the crop whose nutrient the bed
        /// has most of; so after turnips (N) come flax or carrots (K). A bed rests rather than starve a crop: nothing is
        /// sown where the best of them would find no more than 20 of its nutrient (any=true sows it anyway).
        /// </summary>
        static SeedLot SeedForBed(float[] nut, List<SeedLot> lots, bool any, float minimum)
        {
            SeedLot best = null;
            float bestN = -1;
            foreach (SeedLot l in lots)
            {
                if (l.Count - l.Planned <= 0) continue;
                float v = nut[l.Nutrient];
                bool better = v > bestN + 0.01f;
                if (!better && best != null && Math.Abs(v - bestN) <= 0.01f)
                {
                    if (best.Pos != null && l.Pos == null) better = true;          // the bag before a store
                    else if ((best.Pos == null) == (l.Pos == null) && l.Count - l.Planned > best.Count - best.Planned) better = true;
                }
                if (better) { best = l; bestN = v; }
            }
            if (best == null || (!any && bestN <= minimum)) return null;
            return best;
        }

        /// <summary>
        /// sow [what=seeds-…] [x= z= | pos= | area=x1,z1,x2,z2] [r=8] [n=] [look=true] [any=true] [fetch=false]: sows the
        /// empty beds around with crop rotation: each bed gets the crop whose nutrient it has most of (SeedForBed). Seeds
        /// that suit beds better than those in the bag are taken from the stores within 16 m first, as a farmer goes to
        /// the barn for them (fetch=false: the bag only). what= sows only that. look=true tells the beds' nutrients and
        /// what would go where. minNutrient=20 sets the required nutrient floor (exclusive; any=true overrides it).
        /// </summary>
        IEnumerable<object> SowSkill(JObject o)
        {
            if ((bool?)o["fertilize"] ?? false)
            {
                foreach (object s in FertilizeSkill(o)) yield return s;
                yield break;
            }
            bool look = (bool?)o["look"] ?? false;
            bool any = (bool?)o["any"] ?? false;
            bool fetch = (bool?)o["fetch"] ?? true;
            float minimum = (float?)o["minNutrient"] ?? 20;
            if (float.IsNaN(minimum) || float.IsInfinity(minimum) || minimum < 0 || minimum > 100)
                throw new TaskFail("minNutrient must be between 0 and 100");
            int r = Math.Min(24, (int?)o["r"] ?? 8);
            int most = (int?)o["n"] ?? 1000;
            int[] area = AreaArg(o);
            string what = (string)o["what"] ?? (string)o["text"];
            System.Func<ItemStack, bool> named = what == null ? null : Matcher(what.Trim());
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            string forPlayer = ForPlayer(o);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<Block, bool> allowed = crop => crop != null && (named != null || !NotInBeds(crop));

            // The seeds in the bag and hand, by kind; then those in the stores nearby.
            var lots = new List<SeedLot>();
            var slots = new List<ItemSlot>();
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            slots.Add(bot.RightHandItemSlot);
            foreach (ItemSlot s in slots)
            {
                if (s == null || s.Empty || (named != null && !named(s.Itemstack))) continue;
                Block crop = CropOf(s.Itemstack);
                if (!allowed(crop)) continue;
                string k = s.Itemstack.Collectible.Code.ToShortString();
                SeedLot lot = lots.Find(l => l.Code == k && l.Pos == null);
                if (lot == null) { lot = new SeedLot { Code = k, Crop = crop }; lots.Add(lot); }
                lot.Count += s.StackSize;
            }
            Vec3d around = area == null ? center : new Vec3d((area[0] + area[2]) / 2.0 + 0.5, center.Y, (area[1] + area[3]) / 2.0 + 0.5);
            if (fetch)
            {
                foreach (BlockPos p in Containers(around, 16, 4))
                {
                    if (Locked(p)) continue;
                    IInventory inv = InventoryAt(ba.GetBlockEntity(p));
                    if (inv == null) continue;
                    for (int k = 0; k < inv.Count; k++)
                    {
                        ItemSlot s = inv[k];
                        if (s == null || s.Empty || (named != null && !named(s.Itemstack))) continue;
                        Block crop = CropOf(s.Itemstack);
                        if (!allowed(crop)) continue;
                        string code = s.Itemstack.Collectible.Code.ToShortString();
                        SeedLot lot = lots.Find(l => l.Code == code && l.Pos != null && l.Pos.Equals(p));
                        if (lot == null) { lot = new SeedLot { Code = code, Crop = crop, Pos = p }; lots.Add(lot); }
                        lot.Count += s.StackSize;
                    }
                }
            }

            // The empty beds and what each takes best.
            List<Bed> beds = BedsAround(center, r, area);
            if (o["fieldY"] != null) beds.RemoveAll(b => b.Pos.Y != (int)o["fieldY"]);
            var plan = new List<BlockPos>();
            var seedFor = new Dictionary<long, SeedLot>();
            var sb = new StringBuilder();
            int empty = 0;
            var notes = new List<string>();
            var resting = new int[3];
            int poor = 0;
            foreach (Bed b in beds)
            {
                if (b.Crop != null || !b.Be.CanPlant()) continue;
                empty++;
                string why = WorkBlocked(b.Pos.UpCopy(), forPlayer);
                if (why != null) { if (notes.Count < 3 && !notes.Contains(why)) notes.Add(why); continue; }
                float[] nut = b.Be.Nutrients;
                SeedLot best = plan.Count < most ? SeedForBed(nut, lots, any, minimum) : null;
                if (look)
                {
                    sb.Append(sb.Length > 0 ? "; " : "").Append(P(b.Pos)).Append(' ').Append(Nutrients(b.Be)).Append(" -> ");
                    if (best == null) sb.Append("rest");
                    else
                    {
                        sb.Append(CropName(best.Crop)).Append(" (").Append(NutrientNames[best.Nutrient]).Append(", ")
                          .Append(Math.Round(NutrientRate(nut[best.Nutrient]) * 100)).Append('%')
                          .Append(best.Pos != null ? ", from the store at " + P(best.Pos) : "").Append(')');
                    }
                }
                if (best == null)
                {
                    if (plan.Count >= most) continue;
                    if (Math.Max(nut[0], Math.Max(nut[1], nut[2])) <= 20) poor++;
                    else resting[nut[0] >= nut[1] && nut[0] >= nut[2] ? 0 : nut[1] >= nut[2] ? 1 : 2]++;
                    continue;
                }
                best.Planned++;
                plan.Add(b.Pos);
                seedFor[Key(b.Pos)] = best;
            }
            string rest = poor > 0 ? poor + " beds too poor to sow (no nutrient above 20): let them rest or fertilize" : null;
            for (int i = 0; i < 3; i++)
            {
                if (resting[i] == 0) continue;
                rest = (rest == null ? "" : rest + "; ") + resting[i] + " beds rest: richest in " + NutrientNames[i] + ", for " + CropsNeeding(i)
                    + " (no such seeds " + (fetch ? "in my bag or the stores within 16 m" : "in my bag") + ")";
            }
            if (!any && minimum != 20)
                notes.Add("sow only above " + minimum + " of the crop's nutrient");
            if (look)
            {
                var seeds = new List<string>();
                foreach (SeedLot l in lots)
                {
                    if (l.Pos != null && ShutAway(ba.GetBlockEntity(l.Pos))) continue;      // a closed store's are learnt by opening it
                    seeds.Add(l.Code + " x" + l.Count + " (" + NutrientNames[l.Nutrient] + ")" + (l.Pos != null ? " in the store at " + P(l.Pos) : "")
                        + (l.Planned > 0 ? ", " + l.Planned + " to sow" : ""));
                }
                job.Status = empty + " empty beds of " + beds.Count + (sb.Length > 0 ? ": " + sb : "") + "; seeds: "
                    + (seeds.Count > 0 ? string.Join(", ", seeds.ToArray()) : "none in my bag or in sight" + (fetch ? " (closed stores near are searched at the sowing)" : ""))
                    + (rest != null ? "; " + rest : "") + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : "");
                yield break;
            }
            if (empty == 0) throw new TaskFail("no empty beds " + (area != null ? "in that area" : "within " + r + " m") + " (" + beds.Count + " beds)");
            if (lots.Count == 0) throw new TaskFail("no seeds " + (what != null ? "like " + what + " " : "") + "in my bag" + (fetch ? " or the stores within 16 m" : "") + " (" + empty + " empty beds); " + CarriedText());
            if (plan.Count == 0) throw new TaskFail("sowed nothing: " + (rest ?? "no seeds suit these beds") + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : ""));

            // What the plan wants from the stores: what the bag lacks of each kind.
            foreach (SeedLot l in lots)
            {
                if (l.Pos == null || l.Planned == 0) continue;
                string code = l.Code;
                Progress("taking " + l.Planned + " " + code + " from the store at " + P(l.Pos));
                string fail = null;
                IEnumerator<object> take = TakeFrom(l.Pos, st => st != null && st.Collectible.Code.ToShortString() == code, l.Planned, false).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!take.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return take.Current;
                }
                if (fail != null && notes.Count < 3) notes.Add(fail);
            }

            string held = bot.RightHandItemSlot.Empty ? null : CodeOf(bot.RightHandItemSlot);
            int sown = 0;
            var got = new Dictionary<string, int>();
            foreach (BlockPos p in Rounds(plan, bot.ServerPos.XYZ))
            {
                SeedLot lot = seedFor[Key(p)];
                string seed = lot.Code;
                var be = ba.GetBlockEntity(p) as BlockEntityFarmland;
                if (be == null || !be.CanPlant()) continue;
                string fail = null;
                IEnumerator<object> walk = ReachFor(p.UpCopy()).GetEnumerator();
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
                if (fail != null) { if (notes.Count < 3 && !notes.Contains(fail)) notes.Add(fail); continue; }
                if (!Equip(st => st != null && st.Collectible.Code.ToShortString() == seed)) continue;
                ItemSlot hand = bot.RightHandItemSlot;
                var aim = new Vec3d(p.X + 0.5, p.Y + 1.0, p.Z + 0.5);
                FaceTowards(aim);
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                var sel = new BlockSelection { Position = p.Copy(), Face = BlockFacing.UP, HitPosition = new Vec3d(0.5, 1, 0.5) };
                // A player may have changed the bed while we walked or animated.
                if (!any && be.Nutrients[lot.Nutrient] <= minimum) continue;
                if (!be.TryPlant(lot.Crop, hand, bot, sel)) continue;
                sapi.World.PlaySoundAt(PlantSound, p.X + 0.5, p.Y + 1, p.Z + 0.5, null, true, 32, 1f);
                hand.TakeOut(1);
                hand.MarkDirty();
                SyncGear();
                sown++;
                string name = CropName(lot.Crop);
                int c;
                got.TryGetValue(name, out c);
                got[name] = c + 1;
                yield return 0.2;
            }
            if (!bot.RightHandItemSlot.Empty && CodeOf(bot.RightHandItemSlot) != held) Unequip();
            if (held != null && (bot.RightHandItemSlot.Empty || CodeOf(bot.RightHandItemSlot) != held)) Equip(st => CodeOf(st) == held);
            if (sown == 0) throw new TaskFail("sowed nothing" + (notes.Count > 0 ? ": " + string.Join("; ", notes.ToArray()) : ""));
            var parts = new List<string>();
            foreach (var kv in got) parts.Add(kv.Key + " x" + kv.Value);
            job.Status = "sowed " + sown + " of " + empty + " empty beds: " + string.Join(", ", parts.ToArray())
                + (rest != null ? "; " + rest : "") + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : "") + "; " + CarriedText();
        }

        // ---- fertilizer ----

        /// <summary>A field of the soil's block entity the game keeps to itself (the fertilizer's slow release and the like).</summary>
        static FieldInfo SoilField(string name)
        {
            for (System.Type t = typeof(BlockEntityFarmland); t != null; t = t.BaseType)
            {
                FieldInfo f = t.GetField(name, BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance);
                if (f != null) return f;
            }
            return null;
        }

        static MethodInfo SoilMethod(string name)
        {
            for (System.Type t = typeof(BlockEntityFarmland); t != null; t = t.BaseType)
            {
                MethodInfo m = t.GetMethod(name, BindingFlags.NonPublic | BindingFlags.Public | BindingFlags.Instance, null, System.Type.EmptyTypes, null);
                if (m != null) return m;
            }
            return null;
        }

        static bool IsFertilizer(ItemStack st) => st != null && st.Collectible.Attributes != null && st.Collectible.Attributes["fertilizerProps"].Exists;

        /// <summary>
        /// One handful of fertilizer from the hand onto the bed, as BlockEntitySoilNutrition.OnBlockInteract does for a player:
        /// its N/P/K into the slow release (up to 150 each), a lasting boost of the soil once per kind (potash), the
        /// overlay on the bed. How much of the main nutrient it took; 0: the bed has all it can hold of it.
        /// </summary>
        float Fertilize(BlockEntitySoilNutrition be, ItemSlot hand)
        {
            JsonObject attrs = hand.Itemstack.Collectible.Attributes;
            JsonObject fp = attrs["fertilizerProps"];
            FieldInfo sf = SoilField("slowReleaseNutrients");
            var slow = sf == null ? null : sf.GetValue(be) as float[];
            if (slow == null) throw new TaskFail("this game version keeps the soil's fertilizer elsewhere (slowReleaseNutrients)");
            float[] add = { fp["n"].AsFloat(0), fp["p"].AsFloat(0), fp["k"].AsFloat(0) };
            float most = 0;
            for (int i = 0; i < 3; i++)
            {
                float a = Math.Min(Math.Max(0f, 150f - slow[i]), add[i]);
                slow[i] += a;
                most = Math.Max(most, a);
            }
            if (most <= 0) return 0;
            JsonObject pb = fp["permaBoost"].Exists ? fp["permaBoost"] : fp["permaboost"];
            string pbCode = pb.Exists ? pb["code"].AsString(null) : null;
            FieldInfo bf = SoilField("PermaBoosts"), ofl = SoilField("originalFertility");
            var boosts = bf == null ? null : bf.GetValue(be) as HashSet<string>;
            var orig = ofl == null ? null : ofl.GetValue(be) as int[];
            if (pbCode != null && boosts != null && orig != null && !boosts.Contains(pbCode))
            {
                orig[0] += pb["n"].AsInt(0);
                orig[1] += pb["p"].AsInt(0);
                orig[2] += pb["k"].AsInt(0);
                boosts.Add(pbCode);
            }
            string tex = attrs["fertilizerTextureCode"].AsString(null);
            FieldInfo of = SoilField("fertilizerOverlayStrength");
            if (tex != null && of != null)
            {
                var overlay = of.GetValue(be) as Dictionary<string, float>;
                if (overlay == null) { overlay = new Dictionary<string, float>(); of.SetValue(be, overlay); }
                float v;
                overlay.TryGetValue(tex, out v);
                overlay[tex] = v + most;
            }
            MethodInfo uq = SoilMethod("updateFertilizerQuad");
            if (uq != null) uq.Invoke(be, null);
            hand.TakeOut(1);
            hand.MarkDirty();
            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/block/dirt"), be.Pos.X + 0.5, be.Pos.Y + 1, be.Pos.Z + 0.5, null, true, 12, 1f);
            be.MarkDirty(true);
            return most;
        }

        /// <summary>
        /// fertilize [what=bonemeal|potash|saltpeter|compost] [x= z= | pos= | area=…] [r=8] [n=1] (the mod's sow fertilize=true):
        /// spreads fertilizer from the bag over the beds as a player does, a handful a click, n a bed; the beds poorest in
        /// what the fertilizer mostly gives come first. A bed takes it slowly (a quarter a game hour) up to 100.
        /// </summary>
        IEnumerable<object> FertilizeSkill(JObject o)
        {
            int r = Math.Min(24, (int?)o["r"] ?? 8);
            int[] area = AreaArg(o);
            int per = Math.Max(1, Math.Min(5, (int?)o["n"] ?? 1));
            string what = (string)o["what"];
            if (what == "fertilizer" || what == "удобрение") what = null;
            System.Func<ItemStack, bool> isFert = st => IsFertilizer(st) && (what == null || st.Collectible.Code.Path.Contains(what));
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            string forPlayer = ForPlayer(o);
            ItemStack sample = null;
            if (!bot.RightHandItemSlot.Empty && isFert(bot.RightHandItemSlot.Itemstack)) sample = bot.RightHandItemSlot.Itemstack;
            for (int i = 0; i < bag.Count && sample == null; i++) if (!bag[i].Empty && isFert(bag[i].Itemstack)) sample = bag[i].Itemstack;
            if (sample == null) throw new TaskFail("no fertilizer " + (what != null ? "like " + what + " " : "") + "in my bag (bonemeal, potash, saltpeter, compost); " + CarriedText());
            JsonObject fp = sample.Collectible.Attributes["fertilizerProps"];
            float[] gives = { fp["n"].AsFloat(0), fp["p"].AsFloat(0), fp["k"].AsFloat(0) };
            int main = gives[2] >= gives[1] && gives[2] >= gives[0] ? 2 : gives[1] >= gives[0] ? 1 : 0;
            string kind = sample.Collectible.Code.ToShortString();
            FieldInfo slowF = SoilField("slowReleaseNutrients");
            if (slowF == null) throw new TaskFail("this game version keeps the soil's fertilizer elsewhere (slowReleaseNutrients)");
            var order = new List<Bed>();
            foreach (Bed b in BedsAround(center, r, area))
            {
                var slow = slowF.GetValue(b.Be) as float[];
                if (slow != null && slow[main] >= 149f) continue;                    // full of it already
                order.Add(b);
            }
            if (order.Count == 0) throw new TaskFail("no bed " + (area != null ? "in that area" : "within " + r + " m") + " has room for " + NutrientNames[main] + " from " + kind);
            order.Sort((a, b) =>
            {
                var sa = slowF.GetValue(a.Be) as float[];
                var sb2 = slowF.GetValue(b.Be) as float[];
                return (a.Be.Nutrients[main] + sa[main]).CompareTo(b.Be.Nutrients[main] + sb2[main]);
            });
            var plan = new List<BlockPos>();
            foreach (Bed b in order) plan.Add(b.Pos);
            string held = bot.RightHandItemSlot.Empty ? null : CodeOf(bot.RightHandItemSlot);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int beds = 0, used = 0;
            var notes = new List<string>();
            bool ran = false;
            foreach (BlockPos p in Rounds(plan, bot.ServerPos.XYZ))
            {
                var be = ba.GetBlockEntity(p) as BlockEntityFarmland;
                if (be == null) continue;
                string why = WorkBlocked(p.UpCopy(), forPlayer);
                if (why != null) { if (notes.Count < 3 && !notes.Contains(why)) notes.Add(why); continue; }
                if (!Equip(isFert)) { ran = true; break; }
                string fail = null;
                IEnumerator<object> walk = ReachFor(p.UpCopy()).GetEnumerator();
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
                if (fail != null) { if (notes.Count < 3 && !notes.Contains(fail)) notes.Add(fail); continue; }
                FaceTowards(new Vec3d(p.X + 0.5, p.Y + 1.0, p.Z + 0.5));
                bool any = false;
                for (int k = 0; k < per; k++)
                {
                    ItemSlot hand = bot.RightHandItemSlot;
                    if (hand.Empty || !isFert(hand.Itemstack))
                    {
                        if (!Equip(isFert)) break;
                        hand = bot.RightHandItemSlot;
                    }
                    PlayAnim("interactstatic");
                    yield return 0.3;
                    StopAnim("interactstatic");
                    if (Fertilize(be, hand) <= 0) break;
                    used++;
                    any = true;
                }
                SyncGear();
                if (any) beds++;
                if (beds > 0 && beds % 5 == 0) Progress("fertilized " + beds + " beds with " + used + " " + kind);
                yield return 0.2;
            }
            if (!bot.RightHandItemSlot.Empty && CodeOf(bot.RightHandItemSlot) != held) Unequip();
            if (held != null && (bot.RightHandItemSlot.Empty || CodeOf(bot.RightHandItemSlot) != held)) Equip(st => CodeOf(st) == held);
            if (beds == 0) throw new TaskFail("fertilized nothing" + (notes.Count > 0 ? ": " + string.Join("; ", notes.ToArray()) : ""));
            job.Status = "fertilized " + beds + " of " + plan.Count + " beds with " + used + " " + kind + " (mostly " + NutrientNames[main] + ")"
                + (ran ? "; it ran out" : "") + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : "") + "; " + CarriedText();
        }
    }
}
