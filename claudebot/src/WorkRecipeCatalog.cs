using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    // The catalogue describes inventory crafting only. Liquids, returned containers,
    // trait recipes and dynamic outputs need their own measured process adapters.
    public partial class WorkRecipeCatalog : ModSystem
    {
        static readonly Dictionary<GridRecipe, string> ids = new Dictionary<GridRecipe, string>();
        public static string Id(GridRecipe recipe) { string id; return ids.TryGetValue(recipe, out id) ? id : null; }
        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;
        public override void StartServerSide(ICoreServerAPI api)
        {
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, () => Export(api));
        }
        static bool Has(JsonObject value) => value != null && value.Exists && value.Token.ToString() != "{}";

        /// <summary>
        /// Recipe attributes that only name the repair material (scale armour's chain part, 15.10: the whole scale,
        /// plate and brigandine armour were missing from the catalogue, and Михаил told the player there was no recipe).
        /// The craft builds the output the game's way (GenerateOutputStack), so they change nothing for it.
        /// </summary>
        static bool RepairOnly(JsonObject value)
        {
            var o = value?.Token as JObject;
            if (o == null) return false;
            foreach (var p in o.Properties()) if (p.Name != "repairMat") return false;
            return true;
        }

        /// <summary>The game's codes that satisfy an ingredient (a wildcard with its tags and allowed variants).</summary>
        static JArray Options(IEnumerable collectibles, Dictionary<string, List<CollectibleObject>> byCode, CraftingRecipeIngredient ing)
        {
            var names = new List<string>();
            IEnumerable candidates = collectibles;
            if (ing.Code != null && ing.Code.Domain == "game" && !ing.Code.Path.Contains("*") && !ing.Code.Path.Contains("?"))
            {
                List<CollectibleObject> group;
                candidates = byCode.TryGetValue(ing.Code.Path, out group) ? group : new List<CollectibleObject>();
            }
            foreach (CollectibleObject c in candidates)
            {
                if (c?.Code == null || c.Code.Domain != "game") continue;
                if (ing.SatisfiesAsIngredient(new ItemStack(c), false) && !names.Contains(c.Code.Path)) names.Add(c.Code.Path);
            }
            names.Sort(StringComparer.Ordinal);
            return new JArray(names);
        }

        static void Add(JArray recipes, HashSet<string> seen, JObject row)
        {
            string id = Hash(row);
            if (!seen.Add(id)) return;
            row["id"] = id;
            recipes.Add(row);
        }

        /// <summary>
        /// Recipes of other processes than the crafting grid (15.10: «логику проходки по всей цепочке: ковка +
        /// крафт + отмачивание… все крафтовые цепочки должны поддерживаться»), each with its kind for the planner:
        /// smith — a piece forged on the anvil from ingots (42 voxels an ingot); barrel — sealed or instant mixes, liquids
        /// in litres; ground — a thing laid on the ground and worked with a tool (a soaked hide scraped with a knife).
        /// </summary>
        static void ExportProcesses(ICoreServerAPI api, IEnumerable collectibles, Dictionary<string, List<CollectibleObject>> byCode, JArray recipes, HashSet<string> seen)
        {
            var reg = api.ModLoader.GetModSystem<RecipeRegistrySystem>();
            var smithing = reg == null ? null : typeof(RecipeRegistrySystem).GetField("SmithingRecipes")?.GetValue(reg) as IEnumerable;
            if (smithing != null)
                foreach (object o in smithing)
                {
                    var ing = Member(o, "Ingredient") as CraftingRecipeIngredient;
                    var output = Member(o, "Output") as JsonItemStack;
                    var voxels = Member(o, "Voxels") as bool[,,];
                    if (ing == null || output?.ResolvedItemstack == null || voxels == null) continue;
                    if (output.ResolvedItemstack.Collectible.Code.Domain != "game") continue;
                    int count = 0;
                    foreach (bool v in voxels) if (v) count++;
                    var options = Options(collectibles, byCode, ing);
                    if (options.Count == 0 || options.Count > 64) continue;
                    bool ingots = true;
                    foreach (JToken t in options) if (!((string)t).StartsWith("ingot-")) ingots = false;
                    var name = Member(o, "Name") as AssetLocation;
                    Add(recipes, seen, new JObject {
                        ["kind"] = "smith", ["output"] = output.ResolvedItemstack.Collectible.Code.Path,
                        ["quantity"] = Math.Max(1, output.ResolvedItemstack.StackSize),
                        ["needs"] = new JArray(new JObject { ["options"] = options, ["n"] = ingots ? Math.Max(1, (count + 41) / 42) : 1,
                            ["tool"] = false, ["wear"] = 0 }),
                        ["recipe"] = output.ResolvedItemstack.Collectible.Code.Path, ["name"] = name?.Path, ["voxels"] = count });
                }
            var barrels = reg == null ? null : typeof(RecipeRegistrySystem).GetField("BarrelRecipes")?.GetValue(reg) as IEnumerable;
            if (barrels != null)
                foreach (object o in barrels)
                {
                    var br = o as BarrelRecipe;
                    var output = br?.Output;
                    if (output?.ResolvedItemstack == null || br.Ingredients == null) continue;
                    if (output.ResolvedItemstack.Collectible.Code.Domain != "game") continue;
                    var needs = new JArray();
                    bool ok = true;
                    foreach (BarrelRecipeIngredient ing in br.Ingredients)
                    {
                        var options = Options(collectibles, byCode, ing);
                        if (options.Count == 0 || options.Count > 64) { ok = false; break; }
                        if (ing.Litres > 0)
                            needs.Add(new JObject { ["options"] = options, ["n"] = ing.Litres, ["litres"] = true,
                                ["consume"] = ing.ConsumeLitres ?? ing.Litres, ["exact"] = ing.ConsumeLitres == null, ["tool"] = false, ["wear"] = 0 });
                        else
                            needs.Add(new JObject { ["options"] = options, ["n"] = ing.Quantity,
                                ["consume"] = ing.ConsumeQuantity ?? ing.Quantity, ["exact"] = ing.ConsumeQuantity == null, ["tool"] = false, ["wear"] = 0 });
                    }
                    if (!ok || needs.Count == 0) continue;
                    float litres = output.Litres;
                    Add(recipes, seen, new JObject {
                        ["kind"] = "barrel", ["output"] = output.ResolvedItemstack.Collectible.Code.Path,
                        ["quantity"] = litres > 0 ? (JToken)litres : Math.Max(1, output.ResolvedItemstack.StackSize),
                        ["liquid"] = litres > 0, ["sealHours"] = br.SealHours, ["needs"] = needs, ["code"] = br.Code });
                }
            foreach (CollectibleObject c in collectibles)
            {
                if (c?.Code == null || c.Code.Domain != "game" || c.CollectibleBehaviors == null) continue;
                foreach (CollectibleBehavior b in c.CollectibleBehaviors)
                {
                    var gp = b as CollectibleBehaviorGroundStoredProcessable;
                    if (gp == null) continue;
                    ItemStack made = gp.RemainingItem?.ResolvedItemstack;
                    if (made == null && gp.ProcessedStacks != null && gp.ProcessedStacks.Length > 0) made = gp.ProcessedStacks[0]?.ResolvedItemstack;
                    if (made == null || made.Collectible.Code.Domain != "game") continue;
                    var needs = new JArray(new JObject { ["options"] = new JArray(c.Code.Path), ["n"] = 1, ["tool"] = false, ["wear"] = 0 });
                    Add(recipes, seen, new JObject {
                        ["kind"] = "ground", ["output"] = made.Collectible.Code.Path, ["quantity"] = Math.Max(1, made.StackSize),
                        ["needs"] = needs, ["tool"] = gp.Tool.HasValue ? gp.Tool.Value.ToString().ToLowerInvariant() : null,
                        ["seconds"] = gp.ProcessTime });
                }
            }
            ExportCasts(api, collectibles, recipes, seen);
            ExportFired(api, collectibles, recipes, seen);
            ExportShaped(api, collectibles, byCode, recipes, seen);
            ExportKitchen(api, collectibles, recipes, seen);
            ExportProduction(api, collectibles, recipes, seen);
        }

        static JObject Need(JArray options, double n, bool tool = false, int every = 0, double extra = 0)
        {
            var need = new JObject { ["options"] = options, ["n"] = n, ["tool"] = tool, ["wear"] = 0 };
            if (every > 1) need["every"] = every;           // one lot serves so many batches (a kiln's grass for its 4 bowls)
            if (extra > 0) need["extra"] = extra;           // and so much once per action (the fire's first logs)
            return need;
        }

        static JArray Codes(List<string> codes)
        {
            codes.Sort(StringComparer.Ordinal);
            return new JArray(codes);
        }

        static string Output(JsonItemStack js) => js?.ResolvedItemstack?.Collectible?.Code?.Domain == "game" ? js.ResolvedItemstack.Collectible.Code.Path : null;

        /// <summary>
        /// A cast (`smelt metal=… mold=… take=true`, Smelting.cs): nuggets of each metal of an alloy in the game's shares (the
        /// same split the smelt takes, AlloyCounts), a mold of the kind (any colour; a tool unless it breaks when filled, the
        /// anvil's), a fired crucible (a tool) and fuel hot enough for the metal, as many pieces as the smelt brings.
        /// </summary>
        /// <summary>The fuels one brings to a hot fire: firewood, charcoal, coke, the coals, peat (tin melts on almost anything —
        /// planks and hay too, not what a smith carries).</summary>
        static bool SmithFuel(CollectibleObject c)
        {
            var cp = c?.CombustibleProps;
            if (c?.Code == null || cp == null || cp.BurnDuration <= 0 || cp.BurnTemperature <= 0) return false;
            if (c is BlockCookingContainer || c is BlockSmeltingContainer || c is BlockLiquidContainerBase) return false;
            return c.Attributes != null && c.Attributes["firepitConstructable"].AsBool(false)
                || c.Code.Path == "charcoal" || c.Code.Path == "coke" || c.Code.Path.StartsWith("peatbrick", StringComparison.Ordinal)
                || c.Code.Path.StartsWith("ore-", StringComparison.Ordinal) && c.Code.Path.Contains("coal") || c.Code.Path == "ore-lignite" || c.Code.Path == "ore-anthracite";
        }

        static void ExportCasts(ICoreServerAPI api, IEnumerable collectibles, JArray recipes, HashSet<string> seen)
        {
            var nuggets = new Dictionary<string, List<string>>();
            var melts = new Dictionary<string, float>();
            var crucibles = new List<string>();
            var fuels = new List<CollectibleObject>();
            float hottest = 0;
            var molds = new Dictionary<string, List<Block>>();
            foreach (CollectibleObject c in collectibles)
            {
                if (c?.Code == null || c.Code.Domain != "game") continue;
                string metal = ClaudeBotSystem.MetalOf(new ItemStack(c));
                if (metal != null)
                {
                    List<string> list;
                    if (!nuggets.TryGetValue(metal, out list)) nuggets[metal] = list = new List<string>();
                    list.Add(c.Code.Path);
                    float mp0;
                    melts.TryGetValue(metal, out mp0);
                    melts[metal] = Math.Max(mp0, c.CombustibleProps.MeltingPoint);
                }
                if (c is BlockSmeltingContainer && !(c is BlockSmeltedContainer) && c.Code.Path.EndsWith("-fired", StringComparison.Ordinal)) crucibles.Add(c.Code.Path);
                var cp = c.CombustibleProps;
                if (SmithFuel(c))
                {
                    fuels.Add(c);
                    hottest = Math.Max(hottest, cp.BurnTemperature);
                }
                var b = c as Block;
                string color = b?.Variant["color"];
                if (b != null && color != null && (b is BlockToolMold || b is BlockIngotMold) && b.Code.Path.Contains("-fired"))
                {
                    string kind = b.Code.Path.Replace("-" + color + "-", "-*-");
                    if (kind.EndsWith("-" + color, StringComparison.Ordinal)) kind = kind.Substring(0, kind.Length - color.Length) + "*";
                    List<Block> same;
                    if (!molds.TryGetValue(kind, out same)) molds[kind] = same = new List<Block>();
                    same.Add(b);
                }
            }
            if (crucibles.Count == 0) return;
            // The metals a crucible on a campfire melts: the plain ones of the nuggets, and the game's alloys of them.
            var casts = new List<object[]>();                 // name, metals, min shares, max shares
            var reg = api.ModLoader.GetModSystem<RecipeRegistrySystem>();
            var alloys = reg == null ? null : typeof(RecipeRegistrySystem).GetField("MetalAlloys")?.GetValue(reg) as IEnumerable;
            if (alloys != null)
                foreach (object o in alloys)
                {
                    var r = o as AlloyRecipe;
                    string outp = Output(r?.Output);
                    if (outp == null || !outp.StartsWith("ingot-") || r.Ingredients == null) continue;
                    var ms = new List<string>();
                    var lo = new List<double>();
                    var hi = new List<double>();
                    foreach (MetalAlloyIngredient ing in r.Ingredients)
                    {
                        string p = ing.ResolvedItemstack?.Collectible?.Code?.Path;
                        if (p == null || !p.StartsWith("ingot-") || !nuggets.ContainsKey(p.Substring(6))) { ms = null; break; }
                        ms.Add(p.Substring(6));
                        lo.Add(ing.MinRatio);
                        hi.Add(ing.MaxRatio);
                    }
                    if (ms == null || ms.Count == 0) continue;
                    casts.Add(new object[] { outp.Substring(6), ms.ToArray(), lo.ToArray(), hi.ToArray() });
                }
            // A plain metal from its own nuggets and bits — not an alloy: `smelt metal=tinbronze` takes copper and tin by the
            // alloy's recipe, never bronze bits alone.
            var alloyed = new HashSet<string>();
            foreach (object[] a in casts) alloyed.Add((string)a[0]);
            foreach (string m in nuggets.Keys)
                if (!alloyed.Contains(m)) casts.Add(new object[] { m, new[] { m }, new[] { 1.0 }, new[] { 1.0 } });
            foreach (KeyValuePair<string, List<Block>> mk in molds)
            {
                Block mb = mk.Value[0];
                bool ingot = mb is BlockIngotMold;
                int units = ingot ? 100 : (mb.Attributes == null ? 100 : mb.Attributes["requiredUnits"].AsInt(100));
                bool breaks = mb.Attributes != null && mb.Attributes["breaksWhenFilled"].AsBool(false);
                var drops = new List<JsonObject>();
                if (!ingot && mb.Attributes != null)
                {
                    if (mb.Attributes["drop"].Exists) drops.Add(mb.Attributes["drop"]);
                    else if (mb.Attributes["drops"].Exists) drops.AddRange(mb.Attributes["drops"].AsArray());
                }
                var moldCodes = new List<string>();
                foreach (Block b in mk.Value) moldCodes.Add(b.Code.Path);
                int total = Math.Max(1, units / 5);
                foreach (object[] cast in casts)
                {
                    string metal = (string)cast[0];
                    var ms = (string[])cast[1];
                    Item ingotItem = api.World.GetItem(new AssetLocation("game:ingot-" + metal));
                    if (ingotItem == null) continue;
                    float melt = ingotItem.CombustibleProps?.MeltingPoint ?? 0;
                    foreach (string m in ms) melt = Math.Max(melt, melts.ContainsKey(m) ? melts[m] : 0);
                    if (melt <= 0 || melt + 20 > hottest) continue;           // iron and steel: the bloomery, not a crucible
                    int[] counts = ClaudeBotSystem.AlloyCounts((double[])cast[2], (double[])cast[3], total);
                    if (counts == null) continue;
                    var outs = new List<KeyValuePair<string, int>>();
                    if (ingot) outs.Add(new KeyValuePair<string, int>("ingot-" + metal, 1));
                    foreach (JsonObject d in drops)
                    {
                        string code = d["code"].AsString(null);
                        if (code == null) continue;
                        code = code.Replace("{metal}", metal);
                        foreach (KeyValuePair<string, string> v in mb.Variant) code = code.Replace("{" + v.Key + "}", v.Value);
                        CollectibleObject made = d["type"].AsString("item") == "block" ? (CollectibleObject)api.World.GetBlock(new AssetLocation("game", code))
                            : api.World.GetItem(new AssetLocation("game", code));
                        if (made != null) outs.Add(new KeyValuePair<string, int>(made.Code.Path, Math.Max(1, d["quantity"].AsInt(1))));
                    }
                    if (outs.Count == 0) continue;
                    var hot = new List<string>();
                    foreach (CollectibleObject f in fuels) if (f.CombustibleProps.BurnTemperature >= melt + 20 && !hot.Contains(f.Code.Path)) hot.Add(f.Code.Path);
                    if (hot.Count == 0 || hot.Count > 64) continue;
                    foreach (KeyValuePair<string, int> made in outs)
                    {
                        var needs = new JArray();
                        for (int i = 0; i < ms.Length; i++) if (counts[i] > 0) needs.Add(Need(Codes(new List<string>(nuggets[ms[i]])), counts[i]));
                        needs.Add(Need(Codes(new List<string>(moldCodes)), 1, !breaks));
                        needs.Add(Need(Codes(new List<string>(crucibles)), 1, true));
                        needs.Add(Need(Codes(hot), (int)Math.Ceiling((180 + 1.5 * total) / 40.0) + 2));
                        Add(recipes, seen, new JObject { ["kind"] = "cast", ["output"] = made.Key, ["quantity"] = made.Value, ["needs"] = needs,
                            ["metal"] = metal, ["alloy"] = ms.Length > 1, ["mold"] = mk.Key, ["units"] = units });
                    }
                }
            }
        }

        static int LayCapacity(GroundStorageProperties p)
        {
            switch (p.Layout)
            {
                case EnumGroundStorageLayout.SingleCenter: return 1;
                case EnumGroundStorageLayout.Halves: case EnumGroundStorageLayout.WallHalves: return 2;
                case EnumGroundStorageLayout.Quadrants: return 4;
                case EnumGroundStorageLayout.Messy12: return 12;
                case EnumGroundStorageLayout.Stacking: return Math.Max(1, p.StackingCapacity);
            }
            return 1;
        }

        /// <summary>
        /// A pit kiln (`kiln what=…`, Clay.cs): a raw clay piece fires into its fired self (combustibleProps, smelting type
        /// Fire); the kiln's own lot — dry grass, sticks, one kind of fuel — by the game's pitkiln model for that piece, one
        /// lot for as many pieces as the pit holds (its ground storage, MaxFireable).
        /// </summary>
        static void ExportFired(ICoreServerAPI api, IEnumerable collectibles, JArray recipes, HashSet<string> seen)
        {
            Block kiln = api.World.GetBlock(new AssetLocation("game:pitkiln"));
            JsonObject attrs = kiln?.Attributes;
            if (attrs == null || !attrs["modelConfigs"].Exists || !attrs["buildMats"].Exists) return;
            var configs = attrs["modelConfigs"].Token as JObject;
            var mats = attrs["buildMats"].Token as JObject;
            if (configs == null || mats == null) return;
            foreach (CollectibleObject c in collectibles)
            {
                if (c?.Code == null || c.Code.Domain != "game") continue;
                var cp = c.CombustibleProps;
                if (cp == null || cp.SmeltingType != EnumSmeltType.Fire) continue;
                string outp = Output(cp.SmeltedStack);
                var gsb = c.GetBehavior<CollectibleBehaviorGroundStorable>();
                if (outp == null || gsb?.StorageProps == null) continue;
                int cap = Math.Max(1, Math.Min(LayCapacity(gsb.StorageProps), Math.Max(1, gsb.StorageProps.MaxFireable)));
                JArray matCodes = null;
                foreach (JProperty p in configs.Properties())
                    if (ClaudeBotSystem.Glob(p.Name, c.Code.Path)) { matCodes = p.Value["buildMatCodes"] as JArray; break; }
                if (matCodes == null) continue;
                var stages = new Dictionary<string, int>();
                foreach (JToken t in matCodes)
                {
                    int k;
                    stages.TryGetValue((string)t, out k);
                    stages[(string)t] = k + 1;
                }
                var needs = new JArray(Need(new JArray(c.Code.Path), Math.Max(1, cp.SmeltedRatio)));
                bool ok = true;
                foreach (KeyValuePair<string, int> st in stages)
                {
                    var list = mats[st.Key] as JArray;
                    if (list == null || list.Count == 0) { ok = false; break; }
                    var codes = new List<string>();
                    int each = 1;
                    foreach (JToken m in list)
                    {
                        string code = (string)m["code"];
                        bool block = (string)m["type"] == "block";
                        CollectibleObject co = block ? (CollectibleObject)api.World.GetBlock(new AssetLocation("game", code)) : api.World.GetItem(new AssetLocation("game", code));
                        if (co != null) codes.Add(co.Code.Path);
                        each = Math.Max(each, (int?)m["quantity"] ?? 1);
                    }
                    if (codes.Count == 0) { ok = false; break; }
                    needs.Add(Need(Codes(codes), st.Value * each, false, cap));
                }
                if (!ok) continue;
                Add(recipes, seen, new JObject { ["kind"] = "kiln", ["output"] = outp, ["quantity"] = Math.Max(1, cp.SmeltedStack.ResolvedItemstack.StackSize),
                    ["needs"] = needs, ["cap"] = cap });
            }
        }

        /// <summary>Clay forming (`form what=… qty=… clay=…`) and knapping (`knap what=… stone=…`): the game's voxel recipes,
        /// clay as the mod's form counts it (25 voxels a lump past the first slab).</summary>
        static void ExportShaped(ICoreServerAPI api, IEnumerable collectibles, Dictionary<string, List<CollectibleObject>> byCode, JArray recipes, HashSet<string> seen)
        {
            var reg = api.ModLoader.GetModSystem<RecipeRegistrySystem>();
            if (reg == null) return;
            var clay = typeof(RecipeRegistrySystem).GetField("ClayFormingRecipes")?.GetValue(reg) as IEnumerable;
            if (clay != null)
                foreach (object o in clay)
                {
                    var r = o as ClayFormingRecipe;
                    string outp = r == null || !r.Enabled || r.Voxels == null || r.Ingredient == null ? null : Output(r.Output);
                    if (outp == null) continue;
                    int vox = 0;
                    foreach (bool v in r.Voxels) if (v) vox++;
                    var options = Options(collectibles, byCode, r.Ingredient);
                    if (options.Count == 0 || options.Count > 16) continue;
                    int lumps = Math.Max(1, (int)Math.Ceiling((vox - 64) / 25.0)) + 1;
                    Add(recipes, seen, new JObject { ["kind"] = "clayform", ["output"] = outp, ["quantity"] = Math.Max(1, r.Output.ResolvedItemstack.StackSize),
                        ["needs"] = new JArray(Need(options, lumps)), ["voxels"] = vox });
                }
            var knap = typeof(RecipeRegistrySystem).GetField("KnappingRecipes")?.GetValue(reg) as IEnumerable;
            if (knap != null)
                foreach (object o in knap)
                {
                    var r = o as KnappingRecipe;
                    string outp = r == null || !r.Enabled || r.Ingredient == null ? null : Output(r.Output);
                    if (outp == null) continue;
                    var options = Options(collectibles, byCode, r.Ingredient);
                    if (options.Count == 0 || options.Count > 16) continue;
                    Add(recipes, seen, new JObject { ["kind"] = "knap", ["output"] = outp, ["quantity"] = Math.Max(1, r.Output.ResolvedItemstack.StackSize),
                        ["needs"] = new JArray(Need(options, Math.Max(1, r.Ingredient.Quantity))) });
                }
        }

        /// <summary>
        /// The kitchen: roasting on a campfire (`roast`, smelting type Cook below 400 °C, firewood as the mod brings it), the
        /// quern (`grind`, grindingProps), dough (`dough`: a flour and a litre of water the mod fetches) and the clay oven
        /// (`bake`: from dough to the perfect loaf, through its part-baked stage; 5 firewood an oven of 4).
        /// </summary>
        static void ExportKitchen(ICoreServerAPI api, IEnumerable collectibles, JArray recipes, HashSet<string> seen)
        {
            var firewood = new List<string>();
            var waterVessels = new List<string>();
            foreach (CollectibleObject c in collectibles)
            {
                if (c?.Code != null && c.Code.Domain == "game" && c.Attributes != null && c.Attributes["firepitConstructable"].AsBool(false)) firewood.Add(c.Code.Path);
                if (c?.Code != null && c.Code.Domain == "game" && c is BlockLiquidContainerBase lc && !(c is BlockCookingContainer) && lc.CapacityLitres >= 1)
                    waterVessels.Add(c.Code.Path);
            }
            if (firewood.Count == 0) return;
            var fuels = new List<CollectibleObject>();
            foreach (CollectibleObject c in collectibles)
                if (c?.Code != null && c.Code.Domain == "game" && SmithFuel(c)) fuels.Add(c);
            foreach (CollectibleObject c in collectibles)
            {
                if (c?.Code == null || c.Code.Domain != "game") continue;
                var cp = c.CombustibleProps;
                // Calcining (`calcine`, the order `roast what==flint`, Calcining.cs): flint into calcined flint at 1000 °C, on
                // fuel at least that hot (charcoal 1300; firewood 700 will not do), as many pieces as the mod brings.
                string calcined = c is Item && ClaudeBotSystem.Calcinable(new ItemStack(c)) ? Output(cp.SmeltedStack) : null;
                if (calcined != null)
                {
                    var hot = new List<string>();
                    foreach (CollectibleObject f in fuels)
                        if (f.CombustibleProps.BurnTemperature >= cp.MeltingPoint + 20 && !hot.Contains(f.Code.Path) && !(f is Item && ClaudeBotSystem.Calcinable(new ItemStack(f)))) hot.Add(f.Code.Path);
                    if (hot.Count > 0)
                        Add(recipes, seen, new JObject { ["kind"] = "calcine", ["output"] = calcined, ["quantity"] = Math.Max(1, cp.SmeltedStack.ResolvedItemstack.StackSize),
                            ["heat"] = (int)cp.MeltingPoint,
                            ["needs"] = new JArray(Need(new JArray(c.Code.Path), Math.Max(1, cp.SmeltedRatio)), Need(Codes(hot), 1, false, 2, 3)) });
                }
                string cooked = cp == null || cp.SmeltingType != EnumSmeltType.Cook || cp.MeltingPoint <= 0 || cp.MeltingPoint >= 400 || cp.RequiresContainer
                    ? null : Output(cp.SmeltedStack);
                if (cooked != null)
                    Add(recipes, seen, new JObject { ["kind"] = "cook", ["output"] = cooked, ["quantity"] = Math.Max(1, cp.SmeltedStack.ResolvedItemstack.StackSize),
                        ["needs"] = new JArray(Need(new JArray(c.Code.Path), Math.Max(1, cp.SmeltedRatio)), Need(Codes(new List<string>(firewood)), 4, false, 3, 2)) });
                string ground = Output(c.GrindingProps?.GroundStack);
                if (ground != null)
                    Add(recipes, seen, new JObject { ["kind"] = "grind", ["output"] = ground, ["quantity"] = Math.Max(1, c.GrindingProps.GroundStack.ResolvedItemstack.StackSize),
                        ["needs"] = new JArray(Need(new JArray(c.Code.Path), 1)) });
                if (c is Item && c.Code.Path.StartsWith("flour-", StringComparison.Ordinal))
                {
                    Item dough = api.World.GetItem(new AssetLocation("game:dough-" + (c.Variant["type"] ?? c.Code.Path.Substring(6))));
                    if (dough != null)
                        Add(recipes, seen, new JObject { ["kind"] = "dough", ["output"] = dough.Code.Path, ["quantity"] = 1,
                            ["needs"] = new JArray(Need(new JArray(c.Code.Path), 1), Need(Codes(waterVessels),1,true),
                                new JObject { ["options"] = new JArray("waterportion"), ["n"] = 1, ["litres"] = true, ["tool"] = false }) });
                }
                if (c is BlockPie || c.Attributes == null || !c.Attributes["bakingProperties"].Exists) continue;
                BakingProperties bp = BakingProperties.ReadFrom(new ItemStack(c));
                if (bp == null || string.IsNullOrEmpty(bp.ResultCode) || !string.IsNullOrEmpty(bp.InitialCode)) continue;
                if (c.Code.Path.EndsWith("-perfect", StringComparison.Ordinal) || c.Code.Path.EndsWith("-charred", StringComparison.Ordinal)) continue;
                CollectibleObject res = null;
                string next = bp.ResultCode;
                for (int guard = 0; guard < 4 && next != null && !next.Contains("{"); guard++)
                {
                    var loc = new AssetLocation(next);
                    res = (CollectibleObject)api.World.GetItem(loc) ?? api.World.GetBlock(loc);
                    if (res == null || !res.Code.Path.EndsWith("-partbaked", StringComparison.Ordinal)) break;
                    BakingProperties nb = BakingProperties.ReadFrom(new ItemStack(res));
                    next = nb?.ResultCode;
                    res = null;
                }
                if (res == null || res.Code.Domain != "game" || !res.Code.Path.EndsWith("-perfect", StringComparison.Ordinal)) continue;
                Add(recipes, seen, new JObject { ["kind"] = "bake", ["output"] = res.Code.Path, ["quantity"] = 1,
                    ["needs"] = new JArray(Need(new JArray(c.Code.Path), 1), Need(Codes(new List<string>(firewood)), 5, false, 4)) });
            }
        }
        static object Member(object obj, string name)
        {
            var t = obj.GetType();
            return t.GetProperty(name)?.GetValue(obj) ?? t.GetField(name)?.GetValue(obj);
        }
        static string Hash(JObject value)
        {
            // Stable recipe identity, not a security hash. The source compiler
            // intentionally references only the game's small assembly set.
            ulong a = 14695981039346656037UL, b = 1099511628211UL;
            foreach (byte c in Encoding.UTF8.GetBytes(value.ToString(Formatting.None)))
            { unchecked { a = (a ^ c) * 1099511628211UL; b = (b ^ c) * 14029467366897019727UL; } }
            return a.ToString("x16") + b.ToString("x16");
        }
        static void Export(ICoreServerAPI api)
        {
            try
            {
                ids.Clear();
                var recipes = new JArray();
                var seen = new HashSet<string>();
                var optionsCache = new Dictionary<CraftingRecipeIngredient, JArray>();
                var collectibles = typeof(IWorldAccessor).GetProperty("Collectibles").GetValue(api.World) as IEnumerable;
                var byCode = new Dictionary<string, List<CollectibleObject>>();
                foreach (CollectibleObject c in collectibles)
                {
                    if (c?.Code == null || c.Code.Domain != "game") continue;
                    List<CollectibleObject> group;
                    if (!byCode.TryGetValue(c.Code.Path, out group)) byCode[c.Code.Path] = group = new List<CollectibleObject>();
                    group.Add(c);
                }
                var all = typeof(IWorldAccessor).GetProperty("GridRecipes").GetValue(api.World) as IEnumerable;
                foreach (object obj in all)
                {
                    var r = obj as GridRecipe;
                    if (r == null || r.Output?.ResolvedItemStack == null || r.ResolvedIngredients == null) continue;
                    if (Member(r, "Enabled") is bool enabled && !enabled) continue;
                    if (!string.IsNullOrEmpty(Member(r, "RequiresTrait") as string) || Member(r, "CopyAttributesFrom") != null) continue;
                    var output = r.Output.ResolvedItemStack;
                    if (output.Collectible.Code.Domain != "game" || output.Collectible is BlockPie || output.Collectible is ItemNugget) continue;
                    if (Has(r.Attributes)) continue;
                    // The normal chest's type is fixed by this recipe and has no input state.
                    if (Has(r.Output.Attributes) && r.Output.Attributes.Token.ToString(Formatting.None) != "{\"type\":\"normal-generic\"}") continue;
                    var needs = new JArray();
                    bool supported = true;
                    foreach (CraftingRecipeIngredient ing in r.ResolvedIngredients)
                    {
                        if (ing == null) continue;
                        // The plain chest as an input (the trunk: two of them, 19.10 e304 Михаил: «большого сундука в
                        // справочнике нет») is what the chest recipe above makes — no other state to match.
                        bool plainChest = Has(ing.Attributes) && ing.Attributes.Token.ToString(Formatting.None) == "{\"type\":\"normal-generic\"}";
                        if (Has(ing.Attributes) && !plainChest || Has(ing.RecipeAttributes) && !RepairOnly(ing.RecipeAttributes) || Member(ing, "ReturnedStack") != null)
                        { supported = false; break; }
                        JArray options;
                        if (!optionsCache.TryGetValue(ing, out options))
                        {
                            var names = new List<string>();
                            IEnumerable candidates = collectibles;
                            if (ing.Code != null && ing.Code.Domain == "game" && !ing.Code.Path.Contains("*") && !ing.Code.Path.Contains("?"))
                            {
                                List<CollectibleObject> group;
                                candidates = byCode.TryGetValue(ing.Code.Path, out group) ? group : new List<CollectibleObject>();
                            }
                            foreach (CollectibleObject c in candidates)
                            {
                                if (c?.Code == null || c.Code.Domain != "game" || c is BlockLiquidContainerBase) continue;
                                var stack = new ItemStack(c);
                                if (plainChest) stack.Attributes.SetString("type", "normal-generic");     // as the chest recipe makes it
                                if (ing.SatisfiesAsIngredient(stack, false) && (ing.IsTool || c.MatchesForCrafting(stack, r, ing)) && !names.Contains(c.Code.Path)) names.Add(c.Code.Path);
                            }
                            names.Sort(StringComparer.Ordinal);
                            options = new JArray(names);
                            optionsCache[ing] = options;
                        }
                        if (options.Count == 0 || options.Count > 256) { supported = false; break; }
                        needs.Add(new JObject { ["options"] = options.DeepClone(), ["n"] = ing.IsTool ? 1 : ing.Quantity,
                            ["tool"] = ing.IsTool, ["wear"] = ing.IsTool ? ing.ToolDurabilityCost : 0 });
                    }
                    if (!supported || needs.Count == 0) continue;
                    var row = new JObject { ["output"] = output.Collectible.Code.Path, ["quantity"] = Math.Max(1, r.Output.Quantity), ["needs"] = needs };
                    string id = Hash(row);
                    ids[r] = id;
                    if (!seen.Add(id)) continue;
                    row["id"] = id;
                    recipes.Add(row);
                }
                int grid = recipes.Count;
                try { ExportProcesses(api, collectibles, byCode, recipes, seen); }
                catch (Exception e) { api.Logger.Error("[claudebot] Work recipe catalogue: process recipes unavailable: {0}", e); }
                string dir = Path.Combine(GamePaths.DataPath, "claudebots");
                Directory.CreateDirectory(dir);
                string path = Path.Combine(dir, "work-recipes.json"), tmp = path + ".tmp";
                var quenchables = new JArray();
                foreach (CollectibleObject c in collectibles)
                    if (c?.Code != null && c.Code.Domain == "game" && c.GetBehavior<CollectibleBehaviorQuenchable>() != null)
                        quenchables.Add(c.Code.Path);
                var book = new JObject { ["version"] = 1, ["at"] = DateTimeOffset.UtcNow.ToUnixTimeSeconds(), ["recipes"] = recipes,
                    ["heatTreatment"] = 1, ["quenchables"] = quenchables };
                File.WriteAllText(tmp, book.ToString(Formatting.None), new UTF8Encoding(false));
                // The service may be reading the old book that moment (21.10 lab: a restart with the service reloading —
                // «Не удается удалить заменяемый файл»): tried again a few times before giving up.
                for (int attempt = 0; ; attempt++)
                {
                    try
                    {
                        if (File.Exists(path)) File.Replace(tmp, path, null); else File.Move(tmp, path);
                        break;
                    }
                    catch (IOException) when (attempt < 10)
                    {
                        System.Threading.Thread.Sleep(300);
                    }
                }
                api.Logger.Notification("[claudebot] Work recipe catalogue: {0} verified grid variants, {1} process recipes including station production", grid, recipes.Count - grid);
            }
            catch (Exception e) { api.Logger.Error("[claudebot] Work recipe catalogue unavailable: {0}", e); }
        }
    }
}
