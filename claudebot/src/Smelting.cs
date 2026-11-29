using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Smelting like a player: nuggets (or metal bits) into a crucible on a campfire, in proportions the game's alloy
    /// recipe accepts, exactly as much metal as the chosen molds take (5 units a nugget, 100 a side of an ingot mold,
    /// a tool mold its requiredUnits), so nothing is left in the crucible; melted with charcoal (firewood is not hot
    /// enough for copper), poured mold by mold (the player's pour, 2 units every 20 ms, rebuilt here: the game's own
    /// needs a player), and the casts taken out once hard.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation PourSound = new AssetLocation("game:sounds/pourmetal");

        /// <summary>The metal (copper, tin...) a nugget or metal bit melts into, 5 units each; null for anything else.</summary>
        internal static string MetalOf(ItemStack st)
        {
            CombustibleProperties cp = st == null ? null : st.Collectible.CombustibleProps;
            if (cp == null || cp.SmeltedStack == null || cp.SmeltedRatio != 20) return null;
            ItemStack ingot = cp.SmeltedStack.ResolvedItemstack;
            if (ingot == null || !ingot.Collectible.Code.Path.StartsWith("ingot-")) return null;
            return ingot.Collectible.Code.Path.Substring(6);
        }

        /// <summary>The metal molten (or set) in a smelted crucible: tinbronze for crucible-...-smelted with ingot-tinbronze.</summary>
        string SmeltedMetal(ItemStack st)
        {
            ItemStack m = st.Attributes.GetItemstack("output");
            if (m == null || !m.ResolveBlockOrItem(sapi.World)) return null;
            string path = m.Collectible.Code.Path;
            return path.StartsWith("ingot-") ? path.Substring(6) : path;
        }

        /// <summary>One look at a fire that has to stay hot: two more pieces before the last one burns out, lit again if it went out
        /// (fed[0]: how many the bot has put in, to take back what is left when the metal is done).</summary>
        IEnumerable<object> TendFire(BlockPos fp, System.Func<ItemStack, bool> fuel, int[] fed = null)
        {
            var be = sapi.World.BlockAccessor.GetBlockEntity(fp) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("the firepit is gone");
            int f = BagFind(fuel);
            if (be.Inventory[0].StackSize < 2 && f >= 0)
            {
                int moved = bag[f].TryPutInto(sapi.World, be.Inventory[0], 2);
                if (moved > 0) sapi.World.PlaySoundAt(CharcoalSound, fp, 0, null);
                if (fed != null) fed[0] += moved;
                bag[f].MarkDirty();
                SaveBag();
                be.MarkDirty(true);
            }
            if (!be.IsBurning)
            {
                foreach (object s in LightFirepit(fp)) yield return s;
            }
        }

        /// <summary>The game's alloy recipe that makes ingot-{alloy} (read by reflection: a List in the API).</summary>
        AlloyRecipe AlloyFor(string alloy)
        {
            ModSystem reg = sapi.ModLoader.GetModSystem("Vintagestory.GameContent.RecipeRegistrySystem");
            var field = reg == null ? null : reg.GetType().GetField("MetalAlloys");
            var list = field == null ? null : field.GetValue(reg) as System.Collections.IList;
            if (list == null) return null;
            foreach (object o in list)
            {
                var r = o as AlloyRecipe;
                if (r == null || r.Output == null || r.Output.ResolvedItemstack == null) continue;
                if (r.Output.ResolvedItemstack.Collectible.Code.Path == "ingot-" + alloy) return r;
            }
            return null;
        }

        /// <summary>
        /// Nuggets per metal for n in all: every share inside the recipe's range (bounds as the game rounds them),
        /// near the middle of it. Null when no split fits.
        /// </summary>
        internal static int[] AlloyCounts(double[] min, double[] max, int n)
        {
            int k = min.Length;
            var lo = new int[k];
            var hi = new int[k];
            var t = new double[k];
            var c = new int[k];
            int sum = 0;
            for (int i = 0; i < k; i++)
            {
                lo[i] = (int)Math.Ceiling(min[i] * n - 1e-9);
                hi[i] = (int)Math.Floor(max[i] * n + 1e-9);
                t[i] = n * (min[i] + max[i]) / 2;
                c[i] = Math.Max(lo[i], Math.Min(hi[i], (int)Math.Floor(t[i])));
                sum += c[i];
            }
            for (int guard = 0; guard < 4 * n && sum != n; guard++)
            {
                int best = -1;
                double gap = double.MinValue;
                for (int i = 0; i < k; i++)
                {
                    double g = sum < n ? t[i] - c[i] : c[i] - t[i];
                    bool can = sum < n ? c[i] < hi[i] : c[i] > lo[i];
                    if (can && g > gap) { gap = g; best = i; }
                }
                if (best < 0) return null;
                c[best] += sum < n ? 1 : -1;
                sum += sum < n ? 1 : -1;
            }
            return sum == n ? c : null;
        }

        /// <summary>
        /// casts [molds=[[x,y,z],...]] [wait=120]: the hardened casts taken out of the molds named (else every filled mold
        /// within 6 m), nothing smelted — for a pour whose smelt was cut short before its casts were taken (11.10 an order
        /// of Добрыня's agent stopped the smelt while the first copper pickaxe head cooled in its mold). Waits up to wait=
        /// seconds for a cast still cooling.
        /// </summary>
        IEnumerable<object> CastsSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var molds = new List<BlockPos>();
            var moldsArg = o["molds"] as JArray;
            if (moldsArg != null)
            {
                foreach (JToken t in moldsArg)
                {
                    var a = t as JArray;
                    if (a == null || a.Count < 3) throw new TaskFail("molds=[[x,y,z],...]");
                    molds.Add(new BlockPos((int)a[0], (int)a[1], (int)a[2], 0));
                }
            }
            else
            {
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 6, 3, b => b is BlockIngotMold || b is BlockToolMold, 32)) molds.Add(p);
            }
            var pending = new List<BlockPos>();
            foreach (BlockPos p in molds)
            {
                BlockEntity mb = ba.GetBlockEntity(p);
                var im = mb as BlockEntityIngotMold;
                var tm = mb as BlockEntityToolMold;
                if (tm != null && tm.MetalContent != null && tm.FillLevel > 0) pending.Add(p);
                else if (im != null && (im.ContentsLeft != null || im.QuantityMolds >= 2 && im.ContentsRight != null)) pending.Add(p);
            }
            if (pending.Count == 0)
            {
                // A smelt that resumes after an order broke in (Jobs.cs ResumableVerbs) and finds its casts already out.
                if ((bool?)o["_resumedCasts"] ?? false)
                {
                    job.Status = "the casts of this smelt are out of the molds already; " + CarriedText();
                    yield break;
                }
                throw new TaskFail("no cast in " + (moldsArg != null ? "the molds named" : "the molds within 6 m") + NoCastWhy(molds));
            }
            double waitUntil = Seconds + Math.Max(0, Math.Min(900, (double?)o["wait"] ?? 120));
            int casts = 0;
            var castNames = new Dictionary<string, int>();
            Dictionary<string, int> hadCasts = Carried();
            var notes = new List<string>();
            while (pending.Count > 0)
            {
                for (int i = 0; i < pending.Count; i++)
                {
                    BlockPos mp = pending[i];
                    BlockEntity mb = ba.GetBlockEntity(mp);
                    var im = mb as BlockEntityIngotMold;
                    var tm = mb as BlockEntityToolMold;
                    bool done = false;
                    if (tm != null)
                    {
                        if (tm.MetalContent == null) done = true;
                        else if (tm.Shattered)
                        {
                            notes.Add("the mold at " + P(mp) + " is broken");
                            done = true;
                        }
                        else if (!tm.IsFull)
                        {
                            notes.Add("the mold at " + P(mp) + " is only partly filled");
                            done = true;
                        }
                        else if (tm.IsHardened)
                        {
                            foreach (object s in ReachFor(mp)) yield return s;
                            FaceTowards(new Vec3d(mp.X + 0.5, mp.Y + 0.2, mp.Z + 0.5));
                            PlayAnim("interactstatic");
                            yield return 0.4;
                            StopAnim("interactstatic");
                            foreach (ItemStack c in tm.GetStateAwareMoldedStacks())
                            {
                                if (c == null) continue;
                                CountCast(castNames, c);
                                ItemStack rest = PutInBag(c);
                                if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(mp.X + 0.5, mp.Y + 0.5, mp.Z + 0.5));
                                casts++;
                            }
                            EmptyToolMold(tm, mp, !((bool?)o["keepmolds"] ?? false));
                            done = true;
                        }
                    }
                    else if (im != null)
                    {
                        bool leftReady = im.ContentsLeft == null || (im.IsFullLeft && im.IsHardenedLeft);
                        bool rightReady = im.QuantityMolds < 2 || im.ContentsRight == null || (im.IsFullRight && im.IsHardenedRight);
                        if (leftReady && rightReady)
                        {
                            foreach (object s in ReachFor(mp)) yield return s;
                            FaceTowards(new Vec3d(mp.X + 0.5, mp.Y + 0.2, mp.Z + 0.5));
                            for (int side = 0; side < im.QuantityMolds; side++)
                            {
                                im.IsRightSideSelected = side == 1;
                                ItemStack c = im.GetSelectedStateAwareContents();
                                if (c == null || !im.SelectedIsHardened || im.SelectedShattered) continue;
                                PlayAnim("interactstatic");
                                yield return 0.4;
                                StopAnim("interactstatic");
                                CountCast(castNames, c);
                                ItemStack rest = PutInBag(c);
                                if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(mp.X + 0.5, mp.Y + 0.5, mp.Z + 0.5));
                                im.SelectedContents = null;
                                im.SelectedFillLevel = 0;
                                im.MarkDirty(true);
                                sapi.World.PlaySoundAt(IngotSound, mp, 0, null);
                                casts++;
                            }
                            done = true;
                        }
                    }
                    else done = true;
                    if (done)
                    {
                        pending.RemoveAt(i);
                        i--;
                    }
                }
                if (pending.Count == 0 || Seconds >= waitUntil) break;
                yield return 5.0;
            }
            SaveBag();
            string tail = (pending.Count > 0 ? ", " + pending.Count + " molds still cooling" : "")
                + (notes.Count > 0 ? " (" + string.Join("; ", notes.ToArray()) + ")" : "");
            if (casts == 0) throw new TaskFail("took no cast" + tail);
            // Taken out hot: into the water (Quench.cs CoolInWater; iron and steel are not cast).
            var newCodes = new HashSet<string>();
            foreach (var kv in Carried()) { int was; hadCasts.TryGetValue(kv.Key, out was); if (kv.Value > was) newCodes.Add(kv.Key); }
            var cooled = new string[1];
            foreach (object s in CoolInWater(st => newCodes.Contains(CodeOf(st)), bot.ServerPos.XYZ, cooled)) yield return s;
            job.Status = "took " + casts + " casts" + CastsNamed(castNames) + tail + (cooled[0] != null ? "; " + cooled[0] : "") + "; " + CarriedText();
        }

        /// <summary>One cast taken out, by its code (before PutInBag empties the stack).</summary>
        static void CountCast(Dictionary<string, int> names, ItemStack c)
        {
            string code = CodeOf(c);
            if (code == null) return;
            int had;
            names.TryGetValue(code, out had);
            names[code] = had + c.StackSize;
        }

        /// <summary>« (hammerhead-copper x1 — now in my bag)»: what the casts are, said plainly (16.11 «Проба» e163: Василиса's
        /// agent read «took 1 casts» as nothing cast and looked for the copper in the molds for an hour, the head in her bag).</summary>
        static string CastsNamed(Dictionary<string, int> names)
        {
            if (names.Count == 0) return "";
            var parts = new List<string>();
            foreach (var kv in names) parts.Add(kv.Key + " x" + kv.Value);
            return " (" + string.Join(", ", parts.ToArray()) + " — now in my bag)";
        }

        /// <summary>
        /// Why there is no cast to take, said as the world stands (16.11 «Проба» e163: Василиса's `casts` answered «no cast in
        /// the molds within 6 m» three times while her copper sat set in a crucible on the fire 7 m off — the smelt she had cut
        /// short herself — and the agent took it for lost metal and asked how to carry a crucible without tongs): the molds
        /// near and how full, the crucibles with metal (in the hands, the bag, on the fires within 16 m: how much, how hot),
        /// filled molds farther off, casts already in the bag — and what to do about it.
        /// </summary>
        string NoCastWhy(List<BlockPos> looked)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var said = new List<string>();
            var empty = new List<string>();
            foreach (BlockPos p in looked)
            {
                BlockEntity mb = ba.GetBlockEntity(p);
                int u = EmptyMoldUnits(mb);
                if (u > 0 && empty.Count < 3) empty.Add(MoldKind(ba.GetBlock(p).Code.Path) + " at " + P(p) + " (empty, takes " + u + ")");
            }
            if (empty.Count > 0) said.Add("near me: " + string.Join("; ", empty.ToArray()));
            else if (looked.Count == 0) said.Add("no mold stands within 6 m");
            // Metal waiting in a crucible.
            var metal = new List<string>();
            string metalName = null;
            System.Action<ItemStack, string> crucible = (st, where) =>
            {
                if (st == null) return;
                if (st.Collectible is BlockSmeltedContainer)
                {
                    string m = SmeltedMetal(st);
                    if (metalName == null) metalName = m;
                    int units = st.Attributes.GetInt("units");
                    float t = st.Collectible.GetTemperature(sapi.World, st);
                    Item ingot = m == null ? null : sapi.World.GetItem(new AssetLocation("game:ingot-" + m));
                    float melts = ingot == null ? 0 : ingot.GetMeltingPoint(sapi.World, null, new DummySlot(new ItemStack(ingot)));
                    metal.Add(units + " units of " + m + " in a crucible " + where + ", " + (int)t + " °C"
                        + (melts > 0 && t < 0.9f * melts ? " (set: it is melted again before the pour)" : " (molten)"));
                }
            };
            crucible(bot.RightHandItemSlot.Itemstack, "in my hand");
            crucible(bot.LeftHandItemSlot.Itemstack, "in my left hand");
            foreach (ItemSlot s in bag) crucible(s.Empty ? null : s.Itemstack, "in my bag");
            Vec3d me = bot.ServerPos.XYZ;
            foreach (BlockPos fp in FindBlocks(me, 16, 3, b => b is BlockFirepit, 16))
            {
                var fbe = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                if (fbe == null) continue;
                string where = "on the fire at " + P(fp) + " (" + (int)me.DistanceTo(new Vec3d(fp.X + 0.5, fp.Y + 0.5, fp.Z + 0.5)) + " m)";
                crucible(fbe.Inventory[1].Itemstack, where);
                crucible(fbe.Inventory[2].Itemstack, where);
                if (!fbe.Inventory[1].Empty && fbe.Inventory[1].Itemstack.Collectible is BlockSmeltingContainer)
                {
                    var loaded = new List<string>();
                    for (int k = 3; k <= 6; k++)
                    {
                        ItemStack inside = fbe.Inventory[k].Itemstack;
                        if (inside == null) continue;
                        loaded.Add(inside.StackSize + " " + CodeOf(inside));
                        string m = MetalOf(inside);
                        if (metalName == null && m != null) metalName = m;
                    }
                    if (loaded.Count > 0)
                        metal.Add("a crucible " + where + " loaded with " + string.Join(", ", loaded.ToArray()) + ", not melted yet ("
                            + (int)fbe.InputStackTemp + " °C" + (fbe.IsBurning ? ", the fire burns" : ", the fire is out") + ")");
                }
            }
            if (metal.Count > 0)
                said.Add("the metal is not poured yet: " + string.Join("; ", metal.ToArray())
                    + " — smelt" + (metalName != null ? " metal=" + metalName : "") + " takes it up from there: melts it, carries the crucible"
                    + " to an empty mold (mold=… or molds=[[x,y,z]]) and pours; casts only takes out what was poured");
            // Filled molds farther off.
            var far = new List<string>();
            foreach (BlockPos p in FindBlocks(me, 16, 3, b => b is BlockIngotMold || b is BlockToolMold, 32))
            {
                if (looked.Exists(q => q.Equals(p)) || far.Count >= 3) continue;
                BlockEntity mb = ba.GetBlockEntity(p);
                var tm = mb as BlockEntityToolMold;
                var im = mb as BlockEntityIngotMold;
                bool filled = tm != null ? tm.MetalContent != null && tm.FillLevel > 0 : im != null && (im.ContentsLeft != null || im.ContentsRight != null);
                if (filled) far.Add(MoldKind(ba.GetBlock(p).Code.Path) + " at " + P(p) + " (" + (int)me.DistanceTo(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5)) + " m)");
            }
            if (far.Count > 0) said.Add("filled molds farther off: " + string.Join("; ", far.ToArray()) + " — casts molds=[[x,y,z]] takes them out there");
            // Casts taken out earlier.
            var have = new Dictionary<string, int>();
            foreach (ItemSlot s in bag)
            {
                if (s.Empty) continue;
                string path = s.Itemstack.Collectible.Code.Path;
                if (path.StartsWith("ingot-", StringComparison.Ordinal) || path.Contains("head-") || path.StartsWith("blade-", StringComparison.Ordinal))
                    CountCast(have, s.Itemstack);
            }
            if (have.Count > 0)
            {
                var parts = new List<string>();
                foreach (var kv in have) parts.Add(kv.Key + " x" + kv.Value);
                said.Add("already in my bag: " + string.Join(", ", parts.ToArray()));
            }
            if (metal.Count == 0 && far.Count == 0) said.Add("nothing was poured: smelt melts the metal and pours it");
            return said.Count > 0 ? " — " + string.Join(". ", said.ToArray()) : "";
        }

        /// <summary>A tool mold whose cast was taken: emptied, and picked up into the bag as a player takes his mold back
        /// (pickUp; keepmolds=true leaves it standing for the next pour), or — a mold that breaks when filled (the anvil's:
        /// the game will not give its cast to a right click) — broken, as a player breaks it to get the cast.</summary>
        void EmptyToolMold(BlockEntityToolMold tm, BlockPos mp, bool pickUp = false)
        {
            if (tm.BreaksWhenFilled)
            {
                sapi.World.BlockAccessor.SetBlock(0, mp);
                sapi.World.PlaySoundAt(MoldBreakSound, mp, 0, null);
                return;
            }
            tm.MetalContent = null;
            tm.FillLevel = 0;
            tm.MarkDirty(true);
            sapi.World.PlaySoundAt(IngotSound, mp, 0, null);
            if (!pickUp) return;
            // Not left on the floor by the hearth (27.10 Железный Брод: four empty molds stood there as blocks — the
            // neighbours' «у соседа» could not see them, nor the agents in their bags).
            ItemStack mold = tm.Block.OnPickBlock(sapi.World, mp);
            if (mold == null) return;
            sapi.World.BlockAccessor.SetBlock(0, mp);
            ItemStack rest = PutInBag(mold);
            if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(mp.X + 0.5, mp.Y + 0.5, mp.Z + 0.5));
        }

        static readonly AssetLocation MoldBreakSound = new AssetLocation("game:sounds/block/ceramicbreak");

        /// <summary>Units an empty mold takes, 0 for one that is busy (half full, cooling, broken) or not a mold.</summary>
        static int EmptyMoldUnits(BlockEntity be)
        {
            var im = be as BlockEntityIngotMold;
            if (im != null)
            {
                int u = 0;
                if (im.FillLevelLeft == 0 && im.ContentsLeft == null && !im.ShatteredLeft) u += im.RequiredUnits;
                if (im.QuantityMolds >= 2 && im.FillLevelRight == 0 && im.ContentsRight == null && !im.ShatteredRight) u += im.RequiredUnits;
                return u;
            }
            var tm = be as BlockEntityToolMold;
            // (a mold that breaks when filled — the anvil's — takes metal once: it is broken to get the cast out)
            if (tm != null && tm.FillLevel == 0 && tm.MetalContent == null && !tm.Shattered)
                return tm.Block.Attributes == null ? 100 : tm.Block.Attributes["requiredUnits"].AsInt(100);
            return 0;
        }

        /// <summary>Raw ingredients still needed; refuse a different or oversized batch before moving anything.</summary>
        int[] MissingRawMetals(BlockEntityFirepit be, List<string> metals, int[] counts)
        {
            int[] missing = (int[])counts.Clone();
            for (int k = 3; k <= 6; k++)
            {
                ItemStack inside = be.Inventory[k].Itemstack;
                if (inside == null) continue;
                string m = MetalOf(inside);
                int i = m == null ? -1 : metals.IndexOf(m);
                if (i < 0) throw new TaskFail("the crucible contains another material: " + CodeOf(inside));
                missing[i] -= inside.StackSize;
                if (missing[i] < 0) throw new TaskFail("the crucible contains more " + m + " than these molds need; keep this batch for matching molds");
            }
            return missing;
        }

        /// <summary>
        /// Smelts and casts: alloy=tinbronze (or metal=copper for a pure one) into molds=[[x,y,z],...] (else every empty
        /// mold within 6 m of the bot that can take that metal), a crucible and charcoal from the bag or the chests,
        /// on the nearest campfire (or firepit=[x,y,z], or a new one). take=false leaves the casts in the molds.
        /// </summary>
        // What the smelt took off the fire to make room (someone's pot): where, what, how many — SmeltSkill puts it back.
        BlockPos fireAsideAt;
        string fireAsideCode;
        int fireAsideN;

        /// <summary>
        /// smelt (SmeltCore), and whatever it took off the fire to make room goes back on it afterwards — done, failed or
        /// stopped — as the player told Михаил (12.10: «сними горшок, поставь рядом, чтобы не мешал, а потом верни»).
        /// </summary>
        /// <summary>A pattern with * against a code (the mod's compiler has no regular expressions).</summary>
        internal static bool Glob(string pattern, string s)
        {
            string[] parts = pattern.Split('*');
            if (parts.Length == 1) return s == pattern;
            if (!s.StartsWith(parts[0], StringComparison.Ordinal)) return false;
            int i = parts[0].Length;
            for (int k = 1; k < parts.Length - 1; k++)
            {
                int j = s.IndexOf(parts[k], i, StringComparison.Ordinal);
                if (j < 0) return false;
                i = j + parts[k].Length;
            }
            string last = parts[parts.Length - 1];
            return s.Length - i >= last.Length && s.EndsWith(last, StringComparison.Ordinal);
        }

        static readonly int[][] MoldOffsets = {
            new[] { 2, 0 }, new[] { 0, 2 }, new[] { -2, 0 }, new[] { 0, -2 }, new[] { 2, 2 }, new[] { -2, 2 }, new[] { 2, -2 }, new[] { -2, -2 },
            new[] { 1, 2 }, new[] { 2, 1 }, new[] { -1, 2 }, new[] { -2, 1 }, new[] { 1, -2 }, new[] { 2, -1 }, new[] { -1, -2 }, new[] { -2, -1 } };

        /// <summary>Who set each mold standing in the world (claudebots/molds-set.json, "x,y,z" → bot and code): a mold a
        /// resident set by the fire is his, as a player's is (26.10 «Железный Брод» №8: Мирослав's smelt with no mold= poured
        /// his village's last copper into the empty pickaxe mold Тихомир had cast in, his own hammer mold in his bag).</summary>
        static readonly Dictionary<string, JObject> moldsSet = new Dictionary<string, JObject>();
        static string moldsSetPath;

        JObject MoldsSetLedger()
        {
            string path = System.IO.Path.Combine(Vintagestory.API.Config.GamePaths.DataPath, "claudebots", "molds-set.json");
            if (moldsSetPath != path)
            {
                moldsSet.Clear();
                moldsSetPath = path;
                try
                {
                    if (System.IO.File.Exists(path))
                        foreach (var kv in JObject.Parse(System.IO.File.ReadAllText(path)))
                            if (kv.Value is JObject row) moldsSet[kv.Key] = row;
                }
                catch (Exception) { }
            }
            var all = new JObject();
            foreach (var kv in moldsSet) all[kv.Key] = kv.Value;
            return all;
        }

        void MoldSetBy(BlockPos p, string code)
        {
            MoldsSetLedger();
            moldsSet[p.X + "," + p.Y + "," + p.Z] = new JObject { ["bot"] = def.Id, ["code"] = code, ["t"] = Now() };
            try
            {
                System.IO.File.WriteAllText(moldsSetPath + ".tmp", MoldsSetLedger().ToString(Newtonsoft.Json.Formatting.None));
                System.IO.File.Move(moldsSetPath + ".tmp", moldsSetPath, true);
            }
            catch (Exception) { }
        }

        /// <summary>The name of the other resident who set the mold at p (the same mold still standing there), or null.</summary>
        string MoldOwnerOther(BlockPos p)
        {
            MoldsSetLedger();
            JObject row;
            if (!moldsSet.TryGetValue(p.X + "," + p.Y + "," + p.Z, out row)) return null;
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            int who = (int?)row["bot"] ?? 0;
            if (who == def.Id || b?.Code == null || b.Code.Path != (string)row["code"]) return null;
            foreach (ClaudeBotSystem other in mgr.Bots) if (other.Def.Id == who) return other.Def.Name;
            return null;                                            // a resident no more: his mold is anyone's
        }

        /// <summary>A mold's kind as mold= takes it: toolmold-earthyorange-fired-hammer → toolmold-*-fired-hammer.</summary>
        static string MoldKind(string path)
        {
            string[] parts = path.Split('-');
            return parts.Length >= 3 && parts[2] == "fired" ? parts[0] + "-*-" + string.Join("-", parts, 2, parts.Length - 2) : path;
        }

        /// <summary>
        /// A smelt that names no mold: the empty molds within 6 m that take the metal, not another resident's, and the fired
        /// ones in the bag. All of one kind — those standing go into molds (null), else the bag's kind comes back for
        /// MoldByFire; molds of several kinds — which one is asked, as a player would not guess (26.10 №8: Мирослав's copper
        /// went into Тихомир's pickaxe mold, «cast 100 units», his hammer mold in his bag).
        /// </summary>
        string UnnamedMolds(ItemStack metalStack, string metal, List<BlockPos> molds)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var ground = new List<BlockPos>();
            var kinds = new List<string>();
            var where = new List<string>();
            var others = new List<string>();
            foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 6, 3, b => b is BlockIngotMold || b is BlockToolMold, 32))
            {
                BlockEntity mb = ba.GetBlockEntity(p);
                var sink = mb as ILiquidMetalSink;
                if (EmptyMoldUnits(mb) == 0 || sink == null || !sink.CanReceive(metalStack)) continue;
                string k = MoldKind(ba.GetBlock(p).Code.Path);
                string owner = MoldOwnerOther(p);
                if (owner != null) { if (others.Count < 3) others.Add(k + " at " + P(p) + " is " + owner + "'s"); continue; }
                ground.Add(p);
                if (!kinds.Contains(k)) { kinds.Add(k); where.Add(k + " at " + P(p)); }
            }
            string bagKind = null;
            foreach (ItemSlot s in bag)
            {
                Block b = s.Empty ? null : s.Itemstack.Block;
                if (!(b is BlockIngotMold || b is BlockToolMold) || !b.Code.Path.Contains("-fired")) continue;
                string k = MoldKind(b.Code.Path);
                if (kinds.Contains(k)) continue;
                kinds.Add(k);
                where.Add(k + " in my bag");
                if (bagKind == null) bagKind = k;
            }
            string theirs = others.Count > 0 ? " (" + string.Join("; ", others.ToArray()) + ")" : "";
            if (kinds.Count > 1)
                throw new TaskFail("which mold for the " + metal + "? empty molds of " + kinds.Count + " kinds: " + string.Join("; ", where.ToArray())
                    + " — name one: mold=" + kinds[0] + " (or molds=[[x,y,z]])" + theirs);
            if (ground.Count > 0) { molds.AddRange(ground); return null; }
            if (bagKind != null) return bagKind;
            if (others.Count > 0)
                throw new TaskFail("no empty mold of mine for " + metal + " within 6 m" + theirs + ": one of my own — mold=toolmold-*-fired-<tool> (or molds=[[x,y,z]])");
            return null;
        }

        /// <summary>
        /// mold=toolmold-*-fired-pickaxe (15.10, the chain planner, workprocess.py — the player «все крафтовые цепочки»): an
        /// empty mold of that kind standing by the fire the smelt uses, else one from the bag, the ground or the chests near,
        /// set down two blocks from that fire on firm ground as a player sets it (build) — the planner does not see the ground.
        /// </summary>
        IEnumerable<object> MoldByFire(JObject o, string pattern, List<BlockPos> molds)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            pattern = pattern.ToLowerInvariant().Replace("game:", "");
            System.Func<Block, bool> kind = b => b != null && b.Code != null && (b is BlockIngotMold || b is BlockToolMold) && Glob(pattern, b.Code.Path);
            var at = new BlockPos[1];
            foreach (object s in UseFirepit(o, at, f => f.Inventory[1].Empty || f.Inventory[1].Itemstack.Collectible is BlockSmeltingContainer
                                                         || f.Inventory[1].Itemstack.Collectible is BlockSmeltedContainer)) yield return s;
            BlockPos fp = at[0];
            if (fp == null) throw new TaskFail("no firepit near to smelt at (firepit=[x,y,z], or build=true)");
            foreach (BlockPos p in FindBlocks(new Vec3d(fp.X + 0.5, fp.Y + 0.5, fp.Z + 0.5), 4, 2, kind, 16))
            {
                if (EmptyMoldUnits(ba.GetBlockEntity(p)) > 0 && MoldOwnerOther(p) == null)
                {
                    molds.Add(p);
                    yield break;
                }
            }
            System.Func<ItemStack, bool> item = st => st != null && st.Block != null && kind(st.Block);
            // An empty mold of that kind standing farther off (16.11 «Проба» e163/e165: Василиса's hammer mold 7 m from the
            // fire, «форма на семь шагов дальше, чем надо») is picked up and set by the fire, as a player carries his mold over.
            if (CountCarried(item) == 0 && NearestContainerWith(bot.ServerPos.XYZ, 16, item) == null)
            {
                string forPlayerHere = ForPlayer(o);
                var fireAt = new Vec3d(fp.X + 0.5, fp.Y + 0.5, fp.Z + 0.5);
                foreach (BlockPos p in FindBlocks(fireAt, 16, 3, b => kind(b) && b is BlockToolMold, 16))
                {
                    var tm = ba.GetBlockEntity(p) as BlockEntityToolMold;
                    if (tm == null || EmptyMoldUnits(tm) == 0 || MoldOwnerOther(p) != null || ForeignStore(p, forPlayerHere)) continue;
                    foreach (object s in ReachFor(p)) yield return s;
                    tm = ba.GetBlockEntity(p) as BlockEntityToolMold;
                    if (tm == null || EmptyMoldUnits(tm) == 0) continue;
                    ItemStack picked = tm.Block.OnPickBlock(sapi.World, p);
                    if (picked == null) continue;
                    FaceTowards(new Vec3d(p.X + 0.5, p.Y + 0.2, p.Z + 0.5));
                    PlayAnim("interactstatic");
                    yield return 0.4;
                    StopAnim("interactstatic");
                    string pickedCode = CodeOf(picked);
                    ba.SetBlock(0, p);
                    ItemStack rest = PutInBag(picked);
                    if (rest != null)
                    {
                        // No room in the bag: the mold stays where it stood.
                        ba.SetBlock(tm.Block.Id, p);
                        throw new TaskFail("the empty mold " + pickedCode + " stands at " + P(p) + ", " + (int)fireAt.DistanceTo(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5))
                            + " m from the fire at " + P(fp) + ", and my bag has no room to carry it over: make room, or smelt molds=[[" + p.X + "," + p.Y + "," + p.Z + "]] pours there");
                    }
                    SaveBag();
                    Progress("picked up the empty " + pickedCode + " standing at " + P(p) + " (" + (int)fireAt.DistanceTo(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5))
                        + " m from the fire) to set it by the fire");
                    break;
                }
            }
            foreach (object s in Gather("a mold " + pattern, item, 1)) yield return s;
            int bi = BagFind(item);
            ItemStack mold = bi >= 0 ? bag[bi].Itemstack : item(bot.RightHandItemSlot.Itemstack) ? bot.RightHandItemSlot.Itemstack : null;
            if (mold == null) throw new TaskFail("no mold " + pattern + " in my bag, on the ground or in the chests within 16 m");
            string code = mold.Collectible.Code.Path;
            string forPlayer = ForPlayer(o);
            string last = null;
            int tries = 0;
            foreach (int[] d in MoldOffsets)
            {
                BlockPos cell = null;
                foreach (int dy in new[] { 0, -1, 1 })
                {
                    var c = new BlockPos(fp.X + d[0], fp.Y + dy, fp.Z + d[1], 0);
                    Block here = ba.GetBlock(c, BlockLayersAccess.Solid);
                    if (here.Replaceable < 6000 || ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0 || ba.GetBlockEntity(c) != null) continue;
                    if (!ba.GetBlock(c.DownCopy()).SideSolid[BlockFacing.UP.Index] || WorkBlocked(c, forPlayer) != null) continue;
                    cell = c;
                    break;
                }
                if (cell == null) continue;
                var cells = new JArray();               // (new JArray(new JArray(...)) would flatten it to [x,y,z])
                cells.Add(new JArray(cell.X, cell.Y, cell.Z));
                IEnumerator<object> run = PlaceSkill(new JObject { ["what"] = code, ["cells"] = cells }).GetEnumerator();
                string fail = null;
                while (true)
                {
                    try
                    {
                        if (!run.MoveNext()) break;
                    }
                    catch (TaskFail e)
                    {
                        fail = e.Message;
                        break;
                    }
                    yield return run.Current;
                }
                if (EmptyMoldUnits(ba.GetBlockEntity(cell)) > 0)
                {
                    molds.Add(cell);
                    MoldSetBy(cell, code);
                    Progress("set " + code + " by the fire at " + P(cell));
                    yield break;
                }
                last = fail ?? "it did not stand at " + P(cell);
                if (++tries >= 3) break;
            }
            throw new TaskFail("could not set the mold " + code + " by the fire at " + P(fp) + (last != null ? ": " + last : ": no free firm cell two blocks from it"));
        }

        // A batch poured in turns (nuggets=N more than the molds take): how many pours so far, and what all of them gave.
        int pourDepth, pouredSoFar, castsSoFar;
        readonly Dictionary<string, int> castNamesSoFar = new Dictionary<string, int>();

        /// <summary>
        /// smelt (SmeltCore), and whatever it took off the fire to make room goes back on it afterwards. A smelt that another
        /// order broke into is paused and taken up again after it (Jobs.cs ResumableVerbs; 16.11 «Проба» e163: Василиса's
        /// agent cut her own smelts with casts and charcoal, the copper stayed in a crucible on the fire and was taken for
        /// lost): the resumed one goes on from where the world is — the crucible on the fire is SmeltCore's resume, the
        /// molds it had chosen come as molds= (_smeltMolds), and a pour already made is only waited for and taken out (_castsAt).
        /// </summary>
        IEnumerable<object> SmeltSkill(JObject o)
        {
            fireAsideAt = null;
            pourDepth = pouredSoFar = castsSoFar = 0;
            castNamesSoFar.Clear();
            if (o["_castsAt"] is JArray castsAt)
            {
                var co = new JObject { ["molds"] = castsAt.DeepClone(), ["wait"] = 600, ["_resumedCasts"] = true };
                if (o["keepmolds"] != null) co["keepmolds"] = o["keepmolds"].DeepClone();
                foreach (object s in CastsSkill(co)) yield return s;
                yield break;
            }
            IEnumerator<object> run = SmeltCore(o).GetEnumerator();
            try
            {
                while (run.MoveNext()) yield return run.Current;
            }
            finally
            {
                run.Dispose();
                PutBackOnFire();
            }
        }

        /// <summary>The thing set aside for a smelt back on its fire, if the fire's place is free and the bot is by it;
        /// else it stays in the bag and the bot says so.</summary>
        void PutBackOnFire()
        {
            if (fireAsideAt == null || bot == null) return;
            string result = job != null ? job.Status : null;
            BlockPos at = fireAsideAt;
            string code = fireAsideCode;
            int n = fireAsideN;
            fireAsideAt = null;
            var fbe = sapi.World.BlockAccessor.GetBlockEntity(at) as BlockEntityFirepit;
            int i = BagFind(st => st != null && CodeOf(st) == code);
            string why = fbe == null ? "the firepit is gone" : i < 0 ? "it is not in my bag any more"
                : !fbe.Inventory[1].Empty ? "the fire holds " + CodeOf(fbe.Inventory[1])
                : bot.ServerPos.DistanceTo(new Vec3d(at.X + 0.5, at.Y + 0.5, at.Z + 0.5)) > 5 ? "I am not by that fire" : null;
            if (why != null)
            {
                string note = code + " stays in my bag (" + why + "): put it back on the fire at " + P(at) + " later";
                Progress(note);
                if (job != null) job.Status = string.IsNullOrEmpty(result) ? note : result + "; " + note;
                return;
            }
            FaceTowards(new Vec3d(at.X + 0.5, at.Y + 0.5, at.Z + 0.5));
            fbe.Inventory[1].Itemstack = bag[i].TakeOut(Math.Max(1, Math.Min(n, bag[i].StackSize)));
            bag[i].MarkDirty();
            fbe.Inventory[1].MarkDirty();
            fbe.MarkDirty(true);
            SaveBag();
            SyncGear();
            string done = "put " + code + " back on the fire at " + P(at);
            Progress(done);
            if (job != null) job.Status = string.IsNullOrEmpty(result) ? done : result + "; " + done;
        }

        /// <summary>
        /// Tongs (wooden or metal: the game's tool Tongs, heatResistant) into the left hand from the bag, the ground or the
        /// chests within 16 m, as a player holds hot metal; none — a failure that says what for and how they are made (the
        /// need tail stays last: a work plan fetches them from the village's stores, planfetch.py).
        /// </summary>
        IEnumerable<object> TongsInLeftHand(string forWhat)
        {
            IEnumerator<object> run = FetchTo("tongs", true, 16).GetEnumerator();
            string fail = null;
            while (true)
            {
                try
                {
                    if (!run.MoveNext()) break;
                }
                catch (TaskFail e)
                {
                    fail = e.Message;
                    break;
                }
                yield return run.Current;
            }
            if (fail == null) yield break;
            int tag = fail.IndexOf(" {need=", StringComparison.Ordinal);
            string head = tag >= 0 ? fail.Substring(0, tag) : fail, tail = tag >= 0 ? fail.Substring(tag) : "";
            if (head.StartsWith("need tongs:", StringComparison.Ordinal))
                head = "need tongs " + forWhat + " (the game drops anything over 250 °C from a hand without tongs in the other):"
                    + head.Substring("need tongs:".Length) + "; wooden tongs are 6 sticks and a rope: craft what=tongs";
            throw new TaskFail(head + tail);
        }

        /// <summary>A smelt without metal=: the metal the nuggets in the bag smelt into, when they are all of one (22.10 e448:
        /// Михаил's plain «smelt» with only nativesilver and galena nuggets — «what metal?», and the agent did not know the
        /// metal's code). Nuggets of several metals: the failure names each as metal=… with its nuggets.</summary>
        string MetalInBag()
        {
            var found = new Dictionary<string, string>();
            var counts = new Dictionary<string, int>();
            foreach (ItemSlot s in bag)
            {
                string m = s.Empty ? null : MetalOf(s.Itemstack);
                if (m == null) continue;
                int had;
                counts.TryGetValue(m, out had);
                counts[m] = had + s.StackSize;
                string was;
                found.TryGetValue(m, out was);
                string code = s.Itemstack.Collectible.Code.Path;
                if (was == null || !was.Contains(code)) found[m] = was == null ? code : was + "/" + code;
            }
            if (found.Count == 1) foreach (string m in found.Keys) return m;
            if (found.Count == 0) throw new TaskFail("what metal? alloy=tinbronze (bismuthbronze, blackbronze, brass...) or metal=copper (silver, lead, tin…)");
            var named = new List<string>();
            foreach (string m in found.Keys) named.Add("metal=" + m + " (" + counts[m] + " " + found[m] + ")");
            throw new TaskFail("what metal? the nuggets in my bag are of " + found.Count + " metals: " + string.Join(", ", named.ToArray())
                + "; or alloy=tinbronze (bismuthbronze, blackbronze, brass...)");
        }

        /// <summary>
        /// Why a firepit will not melt metal of `need` °C, or null: something not a crucible on it (someone's food), or a fire
        /// burning fuel too cool. The game heats a firepit to the burning piece's burnTemperature (igniteWithFuel: firewood
        /// 700 °C, charcoal 1300; copper melts at 1084), its fuel slot holds one kind, and charcoal is not added to a slot of
        /// firewood. A crucible on it is an earlier smelt to resume: that fire stays.
        /// </summary>
        string SmeltFireUnfit(BlockEntityFirepit f, float need)
        {
            if (f == null) return "is gone";
            ItemStack input = f.Inventory[1].Itemstack;
            if (input != null && (input.Collectible is BlockSmeltingContainer || input.Collectible is BlockSmeltedContainer)) return null;
            if (input != null) return "holds " + CodeOf(input);
            ItemStack fuel = f.Inventory[0].Itemstack;
            if (f.IsBurning && fuel != null && (fuel.Collectible.CombustibleProps?.BurnTemperature ?? 0) < need)
                return "burns " + CodeOf(fuel) + ", too cool";
            return null;
        }

        /// <summary>
        /// Another firepit for a smelt the fire at `fp` will not take: the nearest free one within 8 m of it (ours, in reach,
        /// nothing on it, no too cool fuel burning, no other's work claimed on it), else one of my own built beside it
        /// (OwnFireBeside, not lit: the smelt fuels it with charcoal). at[0] — the firepit, why[0] — why none.
        /// </summary>
        IEnumerable<object> SmeltFireElsewhere(JObject o, BlockPos fp, float need, BlockPos[] at, string[] why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            WorkplaceMemory ledger = Workplaces();
            string owner = WorkplaceMemory.Owner(def.Id, "smelt"), forPlayer = ForPlayer(o);
            System.Func<BlockPos, string> refuse = p =>
            {
                if (ForeignStore(p, forPlayer)) return "in another's claim";
                string unfit = SmeltFireUnfit(ba.GetBlockEntity(p) as BlockEntityFirepit, need);
                if (unfit != null) return unfit;
                string res = "b:" + p.X + "," + p.Y + "," + p.Z;
                StaleRoastClaim(ledger, res, owner, new JObject { ["pos"] = new JArray(p.X, p.Y, p.Z) });
                string held = ledger.Blocked(res, owner, Now());
                if (held != null) return "occupied by " + held;
                return UseSpots(p, AimPointsOf(p)).Count == 0 ? "out of reach" : null;
            };
            var center = new Vec3d(fp.X + 0.5, fp.Y + 0.5, fp.Z + 0.5);
            var refused = new List<string>();
            foreach (BlockPos p in FindBlocks(center, 8, 3, b => b is BlockFirepit && b.Code.Path.IndexOf("construct", StringComparison.Ordinal) < 0, 12))
            {
                if (p.Equals(fp)) continue;
                string no = refuse(p);
                if (no == null) { at[0] = p; yield break; }
                if (refused.Count < 3) refused.Add(P(p) + " " + no);
            }
            var built = new BlockPos[1];
            var noFire = new string[1];
            foreach (object s in OwnFireBeside(center, o, built, noFire, false)) yield return s;
            if (built[0] != null && !built[0].Equals(fp))
            {
                string no = refuse(built[0]);
                if (no == null) { at[0] = built[0]; yield break; }
                noFire[0] = "the one at " + P(built[0]) + " " + no;
            }
            why[0] = (noFire[0] ?? "no place for one") + (refused.Count > 0 ? " (near: " + string.Join("; ", refused.ToArray()) + ")" : "");
        }

        IEnumerable<object> SmeltCore(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // what=ingot-silver as well (22.10 live: Михаил's «smelt what=ingot-nativesilver n=1» — «what metal?»).
            string alloy = (string)o["alloy"] ?? (string)o["metal"] ?? (string)o["what"] ?? MetalInBag();
            alloy = alloy.ToLowerInvariant();
            if (alloy.StartsWith("ingot-")) alloy = alloy.Substring(6);
            if (alloy.StartsWith("nugget-")) alloy = alloy.Substring(7);
            Item ingotItem = sapi.World.GetItem(new AssetLocation("game:ingot-" + alloy));
            if (ingotItem == null)
            {
                // A nugget's name for its metal (22.10 eng-plavka: Михаил's «smelt metal=nativesilver» — «no such metal»):
                // the metal the game smelts that nugget into, galena — lead.
                Item nugget = sapi.World.GetItem(new AssetLocation("game:nugget-" + alloy));
                string smelted = nugget == null ? null : MetalOf(new ItemStack(nugget));
                if (smelted != null)
                {
                    alloy = smelted;
                    ingotItem = sapi.World.GetItem(new AssetLocation("game:ingot-" + alloy));
                }
            }
            if (ingotItem == null) throw new TaskFail("no such metal: " + alloy + " (the ingot's metal: metal=copper, tin, lead, silver, gold…)");
            var metalStack = new ItemStack(ingotItem);
            // The metals and their shares.
            var metals = new List<string>();
            var mins = new List<double>();
            var maxs = new List<double>();
            AlloyRecipe recipe = AlloyFor(alloy);
            if (recipe != null)
            {
                foreach (MetalAlloyIngredient ing in recipe.Ingredients)
                {
                    metals.Add(ing.ResolvedItemstack.Collectible.Code.Path.Substring(6));
                    mins.Add(ing.MinRatio);
                    maxs.Add(ing.MaxRatio);
                }
            }
            else
            {
                metals.Add(alloy);
                mins.Add(1);
                maxs.Add(1);
            }
            // The molds and how much they take together.
            var molds = new List<BlockPos>();
            var moldsArg = o["molds"] as JArray;
            if (moldsArg != null)
            {
                foreach (JToken t in moldsArg)
                {
                    var a = t as JArray;
                    if (a == null || a.Count < 3) throw new TaskFail("molds=[[x,y,z],...]");
                    var p = new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
                    if (EmptyMoldUnits(ba.GetBlockEntity(p)) == 0) throw new TaskFail("the mold at " + P(p) + " is not an empty mold");
                    molds.Add(p);
                }
            }
            else if (o["mold"] != null)
            {
                foreach (object s in MoldByFire(o, (string)o["mold"], molds)) yield return s;
            }
            else
            {
                string fromBag = UnnamedMolds(metalStack, alloy, molds);
                if (fromBag != null)
                {
                    Progress("no mold named: the one in my bag, " + fromBag);
                    foreach (object s in MoldByFire(o, fromBag, molds)) yield return s;
                }
            }
            int units = 0;
            var use = new List<BlockPos>();
            foreach (BlockPos p in molds)
            {
                BlockEntity mb = ba.GetBlockEntity(p);
                var sink = mb as ILiquidMetalSink;
                if (sink == null || !sink.CanReceive(metalStack)) continue;   // no tool head of this metal, for one
                int u = EmptyMoldUnits(mb);
                if ((units + u) / 5 > 500) break;                             // one crucible: 4 slots of up to 128 nuggets
                units += u;
                use.Add(p);
            }
            if (units == 0) throw new TaskFail("no empty mold for " + alloy + (moldsArg == null ? " within 6 m (molds=[[x,y,z],...] to name them)" : ""));
            if (job != null)
            {
                // The molds this smelt pours into: a resumption after another order goes on with them (SmeltSkill).
                var chosen = new JArray();
                foreach (BlockPos p in use) chosen.Add(new JArray(p.X, p.Y, p.Z));
                job.Args["_smeltMolds"] = chosen;
            }
            int total = units / 5;
            // nuggets=N: the whole batch into the crucible as a player loads it (4 slots of 128 — 500 here), more than the
            // molds take at once; the rest is poured when the casts are out (the end of SmeltCore). 22.10: Михаил
            // smelted 40 nuggets at a time for one pair of molds, «можно расплавить с запасом и разливать жидкое серебро по
            // формам, когда первая партия остынет».
            int load = Math.Min(500, (int?)o["nuggets"] ?? 0);
            bool ingotsOnly = use.TrueForAll(p => ba.GetBlockEntity(p) is BlockEntityIngotMold);
            if (ingotsOnly) load -= load % 20;                            // whole ingots: no mold left half full
            // Fewer than the molds take: that many, the other molds left empty (22.10 14:18 live: Михаил's «smelt metal=silver
            // nuggets=20» by 4 molds asked for 80).
            if (load > total || (load > 0 && ingotsOnly)) total = load;
            int[] counts = AlloyCounts(mins.ToArray(), maxs.ToArray(), total);
            if (counts == null) throw new TaskFail("no split of " + total + " nuggets fits the " + alloy + " recipe");
            var plan = new List<string>();
            for (int i = 0; i < metals.Count; i++) plan.Add(metals[i] + " " + counts[i]);
            Progress("for " + units + " units of " + alloy + " (" + use.Count + " molds): " + string.Join(", ", plan.ToArray()) + " nuggets");
            // The fire, and how far an earlier try got: a loaded crucible on it, the metal molten in its output slot,
            // or a crucible of this metal gone hard in the hand, the bag or back on the fire. Then on from there.
            var at = new BlockPos[1];
            // A fire free for the crucible first (or one with a crucible on it already: an earlier try to resume).
            foreach (object s in UseFirepit(o, at, f => f.Inventory[1].Empty || f.Inventory[1].Itemstack.Collectible is BlockSmeltingContainer
                                                         || f.Inventory[1].Itemstack.Collectible is BlockSmeltedContainer)) yield return s;
            BlockPos fp = at[0];
            var be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            float alloyMelts = ingotItem.GetMeltingPoint(sapi.World, null, new DummySlot(metalStack));
            float pourMin = 0.9f * alloyMelts;                            // the game's own limit: below it the metal has set
            // A fire burning firewood, or holding someone's food: a free firepit near, else one of my own beside it, as a
            // player goes to the next fire (26.10 «Железный Брод» 09:38: Забава's copper went to the village fire burning
            // firewood with Лада's cattailroot in it — «too cool for copper», «my bag has no room to set it aside» — and
            // the cold firepit 4 m off stood free).
            float heat = alloyMelts;
            foreach (string m in metals)
            {
                Item mi = sapi.World.GetItem(new AssetLocation("game:ingot-" + m));
                if (mi != null) heat = Math.Max(heat, mi.GetMeltingPoint(sapi.World, null, new DummySlot(new ItemStack(mi))));
            }
            string unfit = SmeltFireUnfit(be, heat + 20), elsewhere = "";
            if (unfit != null)
            {
                var other = new BlockPos[1];
                var why = new string[1];
                foreach (object s in SmeltFireElsewhere(o, fp, heat + 20, other, why)) yield return s;
                if (other[0] != null)
                {
                    Progress("the fire at " + P(fp) + " " + unfit + (unfit.EndsWith("too cool") ? " for " + alloy : "")
                        + ": smelting at the firepit at " + P(other[0]));
                    fp = other[0];
                    be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                    o["firepit"] = new JArray(fp.X, fp.Y, fp.Z);
                }
                else elsewhere = "; no other firepit near is free, and none of my own: " + why[0];
            }
            System.Func<ItemStack, bool> isSmelted = st => st != null && st.Collectible is BlockSmeltedContainer && SmeltedMetal(st) == alloy;
            ItemSlot doneSlot = null;
            if (isSmelted(bot.RightHandItemSlot.Itemstack)) doneSlot = bot.RightHandItemSlot;
            else if (isSmelted(be.Inventory[2].Itemstack)) doneSlot = be.Inventory[2];
            else if (isSmelted(be.Inventory[1].Itemstack)) doneSlot = be.Inventory[1];
            else if (BagFind(isSmelted) >= 0) doneSlot = bag[BagFind(isSmelted)];
            bool reheat = doneSlot != null && doneSlot.Itemstack.Collectible.GetTemperature(sapi.World, doneSlot.Itemstack) < pourMin + 30;
            bool rawCrucible = !be.Inventory[1].Empty && be.Inventory[1].Itemstack.Collectible is BlockSmeltingContainer;
            ItemStack rawStack = rawCrucible ? be.Inventory[1].Itemstack : null;
            bool resume = doneSlot != null || rawCrucible;
            // An earlier smelt's crucible on this fire is unfinished work at it, whatever comes of this try (Workplaces.cs).
            if (rawCrucible || doneSlot == be.Inventory[1] || doneSlot == be.Inventory[2]) workplaceUntouched = false;
            // Fewer nuggets at hand than the molds take (no nuggets=): as many whole ingots as they make, the other molds left
            // empty, as a player pours what he has (22.10 13:04 e445: Михаил's 20 silver nuggets, 4 molds by the fire —
            // «I need 80 silver nuggets or bits and have 20», twice, and no ingot). The chests near are looked into first.
            // Those in a crucible an earlier try loaded on this fire count too (22.10 14:15 live: the 20 went into the crucible,
            // the fire could not be lit; every smelt after — «I need 60 silver nuggets and have 0»).
            if (load == 0 && doneSlot == null && ingotsOnly && metals.Count == 1)
            {
                int inCrucible = 0;
                for (int k = 3; rawCrucible && k <= 6; k++)
                {
                    ItemStack inside = be.Inventory[k].Itemstack;
                    if (inside != null && MetalOf(inside) == metals[0]) inCrucible += inside.StackSize;
                }
                foreach (object s in Gather(metals[0] + " nuggets or bits", st => MetalOf(st) == metals[0], total - inCrucible, false)) yield return s;
                int carried = CountCarried(st => MetalOf(st) == metals[0]) + inCrucible;
                if (carried >= 20 && carried < total && carried - carried % 20 >= inCrucible)
                {
                    total = carried - carried % 20;
                    counts = AlloyCounts(mins.ToArray(), maxs.ToArray(), total);
                    Progress("only " + carried + " " + metals[0] + " nuggets" + (inCrucible > 0 ? " (" + inCrucible + " in the crucible on the fire)" : " at hand")
                        + ": " + total / 20 + " ingots, the other molds stay empty");
                }
            }
            // A previous order may have stopped after filling only part of the crucible.
            // Valid output text alone says nothing about the amount or the requested alloy.
            int[] missing = (int[])counts.Clone();
            if (doneSlot == null && rawCrucible) missing = MissingRawMetals(be, metals, counts);
            var got = new Dictionary<string, int>();
            // Tongs in the left hand first, before any nugget goes into the crucible: the molten crucible comes off the fire into
            // the hand, and the game drops anything over 250 °C from a player's hand that has no tongs in the other
            // (InventoryBase.DropSlotIfHot, «Requires tongs to hold»). 16.11 «Проба» e165: Василиса — «перенести тигель без
            // клещей я не умею», her tongs in her bag.
            foreach (object s in TongsInLeftHand("to lift the hot crucible off the fire")) yield return s;
            // Supplies: the nuggets, a crucible, charcoal or better (firewood does not melt copper).
            System.Func<ItemStack, bool> isCrucible = st => st != null && st.Collectible is BlockSmeltingContainer;
            if (doneSlot == null)
            {
                for (int i = 0; i < metals.Count; i++)
                {
                    string m = metals[i];
                    foreach (object s in Gather(m + " nuggets or bits", st => MetalOf(st) == m, missing[i])) yield return s;
                }
                if (!rawCrucible)
                    foreach (object s in Gather("an empty crucible", isCrucible, 1)) yield return s;
            }
            float meltAt = reheat ? alloyMelts : 0;
            for (int i = 0; i < bag.Count; i++)
            {
                if (bag[i].Empty || MetalOf(bag[i].Itemstack) == null || metals.IndexOf(MetalOf(bag[i].Itemstack)) < 0) continue;
                meltAt = Math.Max(meltAt, bag[i].Itemstack.Collectible.CombustibleProps.MeltingPoint);
            }
            foreach (ItemSlot held in new ItemSlot[] { bot.RightHandItemSlot, bot.LeftHandItemSlot })
            {
                if (held.Empty || MetalOf(held.Itemstack) == null || metals.IndexOf(MetalOf(held.Itemstack)) < 0) continue;
                meltAt = Math.Max(meltAt, held.Itemstack.Collectible.CombustibleProps.MeltingPoint);
            }
            for (int k = 3; k <= 6; k++)
            {
                ItemStack inside = be.Inventory[k].Itemstack;
                if (inside != null && MetalOf(inside) != null) meltAt = Math.Max(meltAt, inside.Collectible.CombustibleProps.MeltingPoint);
            }
            float need = meltAt + 20;
            System.Func<ItemStack, bool> hotFuel = st => st != null && st.Collectible.CombustibleProps != null && st.Collectible.CombustibleProps.BurnTemperature >= need
                && st.Collectible.CombustibleProps.BurnDuration > 0 && !(st.Collectible is BlockCookingContainer) && !(st.Collectible is BlockSmeltingContainer);
            int fuelCount = (int)Math.Ceiling((180 + 1.5 * total) / 40.0) + 2;
            var fed = new int[1];       // fuel the bot put into the fire: what is left of it comes back to the bag
            if (doneSlot == null || reheat)
            {
            // What already lies in the fire counts.
            int inFire = !be.Inventory[0].Empty && hotFuel(be.Inventory[0].Itemstack) ? be.Inventory[0].StackSize : 0;
            int toBring = Math.Max(0, fuelCount - inFire);
            if (toBring > 0)
            {
                foreach (object s in Gather("fuel hot enough for " + (int)meltAt + " °C (charcoal, coal or coke)", hotFuel, toBring)) yield return s;
            }

            foreach (object s in ReachFor(fp)) yield return s;
            if (!object.ReferenceEquals(ba.GetBlockEntity(fp), be)) throw new TaskFail("the firepit changed while I fetched supplies");
            if (doneSlot == null && rawCrucible)
            {
                if (!object.ReferenceEquals(be.Inventory[1].Itemstack, rawStack))
                    throw new TaskFail("the crucible changed while I fetched supplies");
                missing = MissingRawMetals(be, metals, counts);
                for (int i = 0; i < metals.Count; i++)
                {
                    string m = metals[i];
                    if (CountCarried(st => MetalOf(st) == m) < missing[i])
                        throw new TaskFail("the crucible's contents changed: not enough " + m + " to finish this batch");
                }
            }
            if ((!resume || (reheat && doneSlot != be.Inventory[1])) && !be.Inventory[1].Empty
                && !(be.Inventory[1].Itemstack.Collectible is BlockSmeltingContainer) && !(be.Inventory[1].Itemstack.Collectible is BlockSmeltedContainer))
            {
                // Someone's thing on the only fire (12.10 a blue clay pot on the base forge's fire, nobody knew whose):
                // off it into the bag, as a player sets it aside; SmeltSkill puts it back on the fire after the smelt.
                ItemStack aside = be.Inventory[1].Itemstack;
                bool room = false;
                for (int b = 0; b < bag.Count && !room; b++)
                {
                    room = bag[b].Empty || (CodeOf(bag[b].Itemstack) == CodeOf(aside)
                                            && bag[b].StackSize + aside.StackSize <= bag[b].Itemstack.Collectible.MaxStackSize);
                }
                if (!room) throw new TaskFail("something is on that fire already: " + CodeOf(aside) + ", and my bag has no room to set it aside" + elsewhere);
                PlayAnim("interactstatic");
                yield return 0.4;
                StopAnim("interactstatic");
                if (!object.ReferenceEquals(ba.GetBlockEntity(fp), be) || !object.ReferenceEquals(be.Inventory[1].Itemstack, aside))
                    throw new TaskFail("the firepit changed while I reached for " + CodeOf(aside));
                ItemStack off = be.Inventory[1].TakeOutWhole();
                be.Inventory[1].MarkDirty();
                string offCode = CodeOf(off);
                int offN = off.StackSize;               // (PutInBag empties the stack it moves)
                ItemStack restOff = PutInBag(off);
                if (restOff != null)
                {
                    be.Inventory[1].Itemstack = restOff;
                    be.Inventory[1].MarkDirty();
                    throw new TaskFail("something is on that fire already: " + CodeOf(restOff) + ", and my bag has no room to set it aside" + elsewhere);
                }
                fireAsideAt = fp.Copy();
                fireAsideCode = offCode;
                fireAsideN = offN;
                SaveBag();
                SyncGear();
                be.MarkDirty(true);
                Progress("took " + fireAsideCode + " off the fire at " + P(fp) + " to make room; it goes back after the smelt");
            }
            if (reheat && doneSlot != be.Inventory[1] && !be.Inventory[1].Empty) throw new TaskFail("something is on that fire already: " + CodeOf(be.Inventory[1]));
            if (!resume) EmptyOutput(be, got);
            // Fuel of the right heat: firewood in the slot has to come out first (a slot holds one kind).
            if (!be.Inventory[0].Empty && !hotFuel(be.Inventory[0].Itemstack))
            {
                if (be.IsBurning) throw new TaskFail("the fire burns " + CodeOf(be.Inventory[0]) + ", too cool for " + alloy + ": let it burn down or use another firepit" + elsewhere);
                ItemStack old = be.Inventory[0].TakeOutWhole();
                ItemStack rest = PutInBag(old);
                if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(fp.X + 0.5, fp.Y + 0.6, fp.Z + 0.5));
                be.Inventory[0].MarkDirty();
            }
            int fi = BagFind(hotFuel);
            if (fi >= 0 && toBring > 0)
            {
                // Two pieces to start, more as they burn (TendFire): all at once, what the melting did not need burned on
                // after the pour (12.10: «уголь внутри костра ещё остался и просто расходуется» — 8 put in, ~3 used).
                fed[0] += bag[fi].TryPutInto(sapi.World, be.Inventory[0], Math.Min(2, Math.Min(toBring, bag[fi].StackSize)));
                bag[fi].MarkDirty();
            }
            // Fuel has already moved. Persist both sides before an animation,
            // interruption or later failure can save the world with an old bag.
            SaveBag();
            be.MarkDirty(true);
            if (reheat)
            {
                // Back onto the fire with it: the crucible heats up to the fire and never turns into anything there.
                if (doneSlot != be.Inventory[1])
                {
                    PlayAnim("interactstatic");
                    yield return 0.4;
                    StopAnim("interactstatic");
                    // Out of where it is first, as a player does: the input slot refuses it while it sits in the output slot.
                    var moving = new DummySlot(doneSlot.TakeOutWhole());
                    doneSlot.MarkDirty();
                    if (moving.TryPutInto(sapi.World, be.Inventory[1], 1) <= 0)
                    {
                        doneSlot.Itemstack = moving.Itemstack;
                        doneSlot.MarkDirty();
                        throw new TaskFail("the firepit would not take the crucible back");
                    }
                    be.Inventory[1].MarkDirty();
                    SaveBag();
                    SyncGear();
                    doneSlot = be.Inventory[1];
                    workplaceUntouched = false;     // the crucible is on the fire: this bot's unfinished work there
                }
                be.MarkDirty(true);
                Progress("the " + alloy + " has set in the crucible (" + (int)be.Inventory[1].Itemstack.Collectible.GetTemperature(sapi.World, be.Inventory[1].Itemstack) + " °C): melting it again");
                foreach (object s in LightFirepit(fp)) yield return s;
                double hotBy = Seconds + 300;
                while (Seconds < hotBy)
                {
                    yield return 2.0;
                    be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                    if (be == null) throw new TaskFail("the firepit is gone");
                    ItemStack c = be.Inventory[1].Itemstack;
                    if (!isSmelted(c)) throw new TaskFail("someone took the crucible off the fire");
                    if (c.Collectible.GetTemperature(sapi.World, c) >= alloyMelts) break;
                    foreach (object s in TendFire(fp, hotFuel, fed)) yield return s;
                }
                doneSlot = be.Inventory[1];
                float now = doneSlot.Itemstack.Collectible.GetTemperature(sapi.World, doneSlot.Itemstack);
                if (now < pourMin + 30) throw new TaskFail("the crucible did not get hot enough in time (" + (int)now + " °C, needs " + (int)alloyMelts + ")");
            }
            else
            {
            // The crucible first; a previous partial load remains on the fire.
            if (!rawCrucible)
            {
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            if (!object.ReferenceEquals(ba.GetBlockEntity(fp), be) || !be.Inventory[1].Empty)
                throw new TaskFail("the firepit or its input changed before I placed the crucible");
            int ci = BagFind(isCrucible);
            // A finished pour leaves the empty crucible in the hand. Gather
            // correctly counts it there; do not index bag[-1] on the next batch.
            ItemSlot crucibleSlot = ci >= 0 ? bag[ci] :
                isCrucible(bot.RightHandItemSlot.Itemstack) ? bot.RightHandItemSlot :
                isCrucible(bot.LeftHandItemSlot.Itemstack) ? bot.LeftHandItemSlot : null;
            if (crucibleSlot == null) throw new TaskFail("the empty crucible is no longer in my bag or hands");
            if (crucibleSlot.TryPutInto(sapi.World, be.Inventory[1], 1) <= 0) throw new TaskFail("the firepit would not take the crucible");
            crucibleSlot.MarkDirty();
            SyncGear();
            be.Inventory[1].MarkDirty();
            workplaceUntouched = false;         // the crucible is on the fire: this bot's unfinished work there (Workplaces.cs)
            }
            // Finish each source stack before advancing to the next. A partly
            // filled destination may take only 20 of a 72-nugget remainder.
            // Inventory transfer is one synchronous operation, so the fire and
            // other actors cannot change a half-loaded batch between yields.
            var sources = new List<ItemSlot>();
            for (int b = 0; b < bag.Count; b++) sources.Add(bag[b]);
            sources.Add(bot.RightHandItemSlot);
            sources.Add(bot.LeftHandItemSlot);
            for (int i = 0; i < metals.Count; i++)
            {
                string m = metals[i];
                int left = missing[i];
                foreach (ItemSlot source in sources)
                {
                    if (left <= 0) break;
                    if (source.Empty || MetalOf(source.Itemstack) != m) continue;
                    while (left > 0 && !source.Empty)
                    {
                        int moved = 0;
                        for (int k = 3; k <= 6 && moved == 0; k++)
                        {
                            if (!be.Inventory[k].Empty && be.Inventory[k].Itemstack.Collectible == source.Itemstack.Collectible)
                                moved = source.TryPutInto(sapi.World, be.Inventory[k], left);
                        }
                        for (int k = 3; k <= 6 && moved == 0; k++)
                        {
                            if (be.Inventory[k].Empty)
                                moved = source.TryPutInto(sapi.World, be.Inventory[k], left);
                        }
                        if (moved <= 0)
                        {
                            SaveBag();
                            SyncGear();
                            be.MarkDirty(true);
                            throw new TaskFail("the crucible's four slots have no room for " + left + " more " + m + "; the partial batch is preserved");
                        }
                        left -= moved;
                        source.MarkDirty();
                    }
                }
                if (left > 0)
                {
                    SaveBag();
                    SyncGear();
                    be.MarkDirty(true);
                    throw new TaskFail("could not put all the " + m + " in (" + left + " short)");
                }
            }
            SaveBag();
            SyncGear();
            be.MarkDirty(true);
            string text = ((InventorySmelting)be.Inventory).GetOutputText();
            if (text == null) throw new TaskFail("the game does not take this mix for " + alloy + " (check the nuggets): nothing is lost, it is still in the crucible");
            Progress(text);
            foreach (object s in LightFirepit(fp)) yield return s;
            double until = Seconds + 240 + 2 * total;
            while (Seconds < until)
            {
                yield return 2.0;
                be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                if (be == null) throw new TaskFail("the firepit is gone");
                if (!be.Inventory[2].Empty && be.Inventory[2].Itemstack.Collectible is BlockSmeltedContainer) break;
                foreach (object s in TendFire(fp, hotFuel, fed)) yield return s;
            }
            if (be.Inventory[2].Empty || !(be.Inventory[2].Itemstack.Collectible is BlockSmeltedContainer))
                throw new TaskFail("the metal did not melt in time (" + (int)be.InputStackTemp + " °C in the crucible)");
            doneSlot = be.Inventory[2];
            }
            }
            // Out with the full crucible, into the right hand.
            ItemSlot hand = bot.RightHandItemSlot;
            if (doneSlot != hand)
            {
                bool onFire = doneSlot == be.Inventory[1] || doneSlot == be.Inventory[2];
                if (onFire)
                {
                    foreach (object s in ReachFor(fp)) yield return s;
                }
                Unequip();
                if (!hand.Empty) throw new TaskFail("my bag is full: no free hand for the crucible");
                PlayAnim("interactstatic");
                yield return 0.4;
                StopAnim("interactstatic");
                hand.Itemstack = doneSlot.TakeOutWhole();
                doneSlot.MarkDirty();
                if (onFire)
                {
                    // The fuel the bot put in and the melting did not use: back into the bag, as a player takes it out of
                    // the slot (only the piece already burning is lost). Never more than it put in: a player's stays.
                    ItemSlot fuelSlot = be.Inventory[0];
                    int back = Math.Min(fed[0], fuelSlot.StackSize);
                    if (back > 0 && hotFuel(fuelSlot.Itemstack))
                    {
                        ItemStack left = fuelSlot.TakeOut(back);
                        ItemStack rest = PutInBag(left);           // what does not fit goes back into the slot
                        if (rest != null && rest.StackSize > 0)
                        {
                            if (fuelSlot.Empty) fuelSlot.Itemstack = rest;
                            else fuelSlot.Itemstack.StackSize += rest.StackSize;
                        }
                        fuelSlot.MarkDirty();
                        Progress("took back " + (back - (rest == null ? 0 : rest.StackSize)) + " " + CodeOf(left) + " the melting did not need");
                    }
                    be.MarkDirty(true);
                }
                hand.MarkDirty();
                SaveBag();
                SyncGear();
            }
            ItemStack cru = hand.Itemstack;
            ItemStack metal = cru.Attributes.GetItemstack("output");
            if (metal == null) throw new TaskFail("the crucible came out empty?");
            metal.ResolveBlockOrItem(sapi.World);
            int have = cru.Attributes.GetInt("units");
            // Pour, mold by mold, side by side.
            int poured = 0;
            foreach (BlockPos mp in use)
            {
                if (have <= 0) break;
                foreach (object s in ReachFor(mp)) yield return s;
                FaceTowards(new Vec3d(mp.X + 0.5, mp.Y + 0.2, mp.Z + 0.5));
                BlockEntity mb = ba.GetBlockEntity(mp);
                var sink = mb as ILiquidMetalSink;
                if (sink == null) continue;
                var im = mb as BlockEntityIngotMold;
                int sides = im != null ? im.QuantityMolds : 1;
                for (int side = 0; side < sides && have > 0; side++)
                {
                    if (im != null) im.IsRightSideSelected = side == 1;
                    if (!sink.CanReceiveAny || !sink.CanReceive(metal)) continue;
                    float temp = cru.Collectible.GetTemperature(sapi.World, cru);
                    if (temp < pourMin) throw new TaskFail("the metal set in the crucible (" + (int)temp + " °C) before it was all poured: " + have + " units left");
                    PlayAnim("pour");
                    sapi.World.PlaySoundAt(PourSound, mp, 0, null);
                    yield return 0.67;                                    // as the game: the pour starts after two thirds of a second
                    for (int tick = 0; tick < 400 && have > 0; tick++)
                    {
                        int amount = Math.Min(10, have);                  // 2 units per 20 ms, per 0.1 s
                        int t = amount;
                        sink.ReceiveLiquidMetal(metal, ref t, temp);
                        int taken = amount - t;
                        if (taken <= 0) break;                            // this side is full
                        have -= taken;
                        poured += taken;
                        yield return 0.1;
                    }
                    StopAnim("pour");
                    sink.OnPourOver();
                    mb.MarkDirty(true);
                }
                cru.Attributes.SetInt("units", have);
                hand.MarkDirty();
            }
            if (have <= 0)
            {
                Block full = cru.Block;
                string empty = full.Attributes == null ? null : full.Attributes["emptiedBlockCode"].AsString(null);
                Block emptyBlock = empty == null ? null : sapi.World.GetBlock(AssetLocation.Create(empty, full.Code.Domain));
                hand.Itemstack = emptyBlock == null ? null : new ItemStack(emptyBlock);
            }
            hand.MarkDirty();
            SyncGear();
            string leftover = have > 0 ? "; " + have + " units are left in the crucible (the molds were full)" : "";
            if (!((bool?)o["take"] ?? true))
            {
                job.Status = "poured " + poured + " units of " + alloy + " into " + use.Count + " molds" + leftover + "; they are cooling at "
                    + string.Join("; ", use.ConvertAll(p => P(p))) + "; " + CarriedText();
                yield break;
            }
            // The casts, once hard (about one game hour in the mold). Poured: a resumption after another order only takes them out.
            if (job != null)
            {
                var poured_ = new JArray();
                foreach (BlockPos p in use) poured_.Add(new JArray(p.X, p.Y, p.Z));
                job.Args["_castsAt"] = poured_;
            }
            Progress("poured " + poured + " units; waiting for the casts to harden");
            double hardBy = Seconds + 600;
            int casts = 0;
            var pending = new List<BlockPos>(use);
            while (pending.Count > 0 && Seconds < hardBy)
            {
                yield return 5.0;
                for (int i = 0; i < pending.Count; i++)
                {
                    BlockPos mp = pending[i];
                    BlockEntity mb = ba.GetBlockEntity(mp);
                    bool done = false;
                    var im = mb as BlockEntityIngotMold;
                    var tm = mb as BlockEntityToolMold;
                    if (im != null)
                    {
                        bool leftReady = im.ContentsLeft == null || (im.IsFullLeft && im.IsHardenedLeft);
                        bool rightReady = im.QuantityMolds < 2 || im.ContentsRight == null || (im.IsFullRight && im.IsHardenedRight);
                        if (leftReady && rightReady)
                        {
                            foreach (object s in ReachFor(mp)) yield return s;
                            FaceTowards(new Vec3d(mp.X + 0.5, mp.Y + 0.2, mp.Z + 0.5));
                            for (int side = 0; side < im.QuantityMolds; side++)
                            {
                                im.IsRightSideSelected = side == 1;
                                ItemStack c = im.GetSelectedStateAwareContents();
                                if (c == null || !im.SelectedIsHardened || im.SelectedShattered) continue;
                                PlayAnim("interactstatic");
                                yield return 0.4;
                                StopAnim("interactstatic");
                                CountCast(castNamesSoFar, c);
                                ItemStack rest = PutInBag(c);
                                if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(mp.X + 0.5, mp.Y + 0.5, mp.Z + 0.5));
                                im.SelectedContents = null;
                                im.SelectedFillLevel = 0;
                                im.MarkDirty(true);
                                sapi.World.PlaySoundAt(IngotSound, mp, 0, null);
                                casts++;
                            }
                            done = true;
                        }
                    }
                    else if (tm != null)
                    {
                        if (tm.MetalContent == null) done = true;
                        else if (tm.IsFull && tm.IsHardened && !tm.Shattered)
                        {
                            foreach (object s in ReachFor(mp)) yield return s;
                            FaceTowards(new Vec3d(mp.X + 0.5, mp.Y + 0.2, mp.Z + 0.5));
                            PlayAnim("interactstatic");
                            yield return 0.4;
                            StopAnim("interactstatic");
                            foreach (ItemStack c in tm.GetStateAwareMoldedStacks())
                            {
                                if (c == null) continue;
                                CountCast(castNamesSoFar, c);
                                ItemStack rest = PutInBag(c);
                                if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(mp.X + 0.5, mp.Y + 0.5, mp.Z + 0.5));
                                casts++;
                            }
                            EmptyToolMold(tm, mp, !((bool?)o["keepmolds"] ?? false));
                            done = true;
                        }
                    }
                    else done = true;
                    if (done)
                    {
                        pending.RemoveAt(i);
                        i--;
                    }
                }
            }
            SaveBag();
            if (job != null && pending.Count == 0) job.Args.Remove("_castsAt");
            pouredSoFar += poured;
            castsSoFar += casts;
            if (have > 0 && pending.Count == 0 && casts > 0 && pourDepth < 30)
            {
                // The molds are free again and the crucible still holds metal: the next pour into the same molds — at once
                // while it is molten, else back on the fire first (the resume above: a set crucible is melted again), as a
                // player goes on until the crucible is empty.
                Progress("took " + casts + " casts; " + have + " units of " + alloy + " left in the crucible: pouring again");
                var again = (JObject)o.DeepClone();
                again.Remove("nuggets");
                again.Remove("mold");
                var ms = new JArray();
                foreach (BlockPos p in use) ms.Add(new JArray(p.X, p.Y, p.Z));
                again["molds"] = ms;
                pourDepth++;
                foreach (object s in SmeltCore(again)) yield return s;
                yield break;
            }
            // The casts out hot (the mold gives one up below 0.3 of the metal's melting point: copper at ~325 °C): into the
            // water, as a player dips them, not carried hot (26.10). Iron never comes here hot: it is not cast.
            var cooled = new string[1];
            if (castsSoFar > 0)
                foreach (object s in CoolInWater(st => st.Collectible.Code.Path.EndsWith("-" + alloy, StringComparison.Ordinal), bot.ServerPos.XYZ, cooled))
                    yield return s;
            job.Status = "cast " + pouredSoFar + " units of " + alloy + ": took " + castsSoFar + " casts" + CastsNamed(castNamesSoFar)
                + (pourDepth > 0 ? " in " + (pourDepth + 1) + " pours" : "")
                + (pending.Count > 0 ? ", " + pending.Count + " molds still cooling at " + string.Join("; ", pending.ConvertAll(p => P(p))) + " (is game time running?)" : "")
                + leftover + (cooled[0] != null ? "; " + cooled[0] : "") + "; " + CarriedText();
        }
    }
}
