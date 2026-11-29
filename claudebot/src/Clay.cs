using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Clay: forming on the ground voxel by voxel as a player does (the game's recipes, layer by layer, removals before
    /// additions, a lump of clay for every 25 voxels), and firing in a pit kiln (grass, sticks and fuel in the game's
    /// build stages, lit with a torch or a firestarter). The game's dialog and clicks need a player; the bot sets the
    /// same voxels and stages itself.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation ClayFormSound = new AssetLocation("game:sounds/player/clayform");
        static readonly MethodInfo SetClayRecipe = typeof(BlockEntityClayForm).GetMethod("setSelectedRecipe", BindingFlags.NonPublic | BindingFlags.Instance);
        static readonly MethodInfo ClayRegen = typeof(BlockEntityClayForm).GetMethod("RegenMeshForNextLayer", BindingFlags.NonPublic | BindingFlags.Instance);
        static readonly FieldInfo KilnStage = typeof(BlockEntityPitKiln).GetField("currentBuildStage", BindingFlags.NonPublic | BindingFlags.Instance);
        static readonly FieldInfo KilnStages = typeof(BlockEntityPitKiln).GetField("buildStages", BindingFlags.NonPublic | BindingFlags.Instance);

        static bool IsClay(ItemStack st) => st != null && st.Collectible is ItemClay;

        /// <summary>The game's clay forming recipes (a generic List in the API, read as IList).</summary>
        System.Collections.IList ClayRecipes()
        {
            ModSystem reg = sapi.ModLoader.GetModSystem("Vintagestory.GameContent.RecipeRegistrySystem");
            FieldInfo f = reg == null ? null : reg.GetType().GetField("ClayFormingRecipes");
            return f == null ? null : f.GetValue(reg) as System.Collections.IList;
        }

        /// <summary>
        /// The recipe for what (an output code such as bowl-blue-raw, a part of one: bowl, crucible, axe, ingotmold,
        /// or a recipe file name: fourbowls) from that clay, qty pieces at once (1, or 4 for the four-piece ones).
        /// </summary>
        ClayFormingRecipe ClayRecipeFor(string what, int? qty, ItemStack clay, out string why)
        {
            why = null;
            System.Collections.IList all = ClayRecipes();
            if (all == null)
            {
                why = "the game's clay recipes are out of reach";
                return null;
            }
            var named = new List<string>();
            ClayFormingRecipe best = null, exact = null;
            var kinds = new List<string>();         // the different things that fit (the clay's colour aside)
            var kindCodes = new List<string>();
            foreach (object o in all)
            {
                var r = o as ClayFormingRecipe;
                if (r == null || !r.Enabled || r.Output == null || r.Output.ResolvedItemstack == null || r.Voxels == null) continue;
                string code = r.Output.ResolvedItemstack.Collectible.Code.Path;
                string file = r.Name == null ? "" : r.Name.Path;
                int slash = file.LastIndexOf('/');
                if (slash >= 0) file = file.Substring(slash + 1);
                if (file.EndsWith(".json")) file = file.Substring(0, file.Length - 5);
                bool byCode = code == what || Array.IndexOf(code.Split('-'), what) >= 0;
                if (!byCode && file != what) continue;
                if (named.Count < 6 && !named.Contains(code + " x" + r.Output.ResolvedItemstack.StackSize)) named.Add(code + " x" + r.Output.ResolvedItemstack.StackSize);
                if (r.Ingredient == null || !r.Ingredient.SatisfiesAsIngredient(clay, false)) continue;
                // qty=4 asks for the four-at-once recipe; without it the one-piece recipe of a thing, or the named file as it is.
                int size = r.Output.ResolvedItemstack.StackSize;
                if (qty.HasValue ? size != qty.Value : byCode && size != 1) continue;
                if (best == null) best = r;
                if (exact == null && (code == what || file == what)) exact = r;
                string kind = ClayKind(code);
                if (!kinds.Contains(kind)) { kinds.Add(kind); kindCodes.Add(code); }
            }
            // A word that fits several different things (23.10 «Рудный Ключ»: Мирослав's «form what=toolmold» for the pick's
            // and the hammer's molds formed the anvil's, the first of the list, the dearest — 9 ingots): which one, not the
            // first.
            if (exact != null) best = exact;
            else if (kinds.Count > 1)
            {
                var opts = new List<string>();
                foreach (string c in kindCodes) opts.Add(ClayChoice(c));
                why = "which one? «" + what + "» fits " + kinds.Count + " things — give what= one of them: " + string.Join("; ", opts.ToArray());
                return null;
            }
            if (best == null)
            {
                why = named.Count == 0 ? "no clay recipe makes " + what
                    : "no recipe for " + what + " from " + CodeOf(clay) + (qty.HasValue ? " " + qty + " at once" : "") + " (there are: " + string.Join(", ", named.ToArray()) + ")";
            }
            return best;
        }

        /// <summary>A clay thing's code without the clay's colour: toolmold-raw-anvil, bowl-raw.</summary>
        static string ClayKind(string code)
        {
            var parts = new List<string>(code.Split('-'));
            parts.RemoveAll(p => p == "blue" || p == "red" || p == "fire");
            return string.Join("-", parts.ToArray());
        }

        /// <summary>The clay forms being worked now, cell → the bot's name (one bot on a form at a time; all bots).</summary>
        static readonly Dictionary<string, string> FormingNow = new Dictionary<string, string>();

        void ReleaseForming(string cell)
        {
            string who;
            if (cell != null && FormingNow.TryGetValue(cell, out who) && who == botName) FormingNow.Remove(cell);
        }

        /// <summary>The clay (red, blue, fire) a begun form is of: its base material, else the colour in its output's code.</summary>
        static string ClayColourOf(string outCode, BlockEntityClayForm be)
        {
            string t = be?.BaseMaterial?.Collectible?.Variant?["type"];
            if (!string.IsNullOrEmpty(t)) return t;
            foreach (string p in outCode.Split('-'))
                if (p == "red" || p == "blue" || p == "fire") return p;
            return null;
        }

        /// <summary>Voxels a begun form still lacks and has too many (by the recipe), and the lumps of clay that takes
        /// (25 voxels a lump; what is cut away and the voxels in hand count).</summary>
        static int LumpsLeft(BlockEntityClayForm be, ClayFormingRecipe r)
        {
            int add, rem;
            VoxelsLeft(be, r, out add, out rem);
            int need = add - be.AvailableVoxels - rem;
            return need <= 0 ? 0 : (int)Math.Ceiling(need / 25.0);
        }

        static void VoxelsLeft(BlockEntityClayForm be, ClayFormingRecipe r, out int add, out int rem)
        {
            add = rem = 0;
            for (int x = 0; x < 16; x++)
                for (int y = 0; y < 16; y++)
                    for (int z = 0; z < 16; z++)
                    {
                        bool want = r.Voxels[x, y, z], has = be.Voxels[x, y, z];
                        if (want && !has) add++;
                        else if (has && !want) rem++;
                    }
        }

        /// <summary>The nearest begun form of this recipe within a few steps of the bot that nobody works now and the bot
        /// may work on, or null. colour: the clay of this forming (red, blue, fire); a form of another clay is left (no blue
        /// lumps on a red piece — review of 5fe507ab).</summary>
        BlockPos BegunFormNear(ClayFormingRecipe recipe, string forPlayer, string colour)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos feet = bot.ServerPos.AsBlockPos, best = null;
            double bestD = double.MaxValue;
            for (int dx = -6; dx <= 6; dx++)
                for (int dz = -6; dz <= 6; dz++)
                    for (int dy = -2; dy <= 2; dy++)
                    {
                        var c = new BlockPos(feet.X + dx, feet.Y + dy, feet.Z + dz, 0);
                        if (!(ba.GetBlock(c, BlockLayersAccess.Solid) is BlockClayForm)) continue;
                        var be = ba.GetBlockEntity(c) as BlockEntityClayForm;
                        if (be?.SelectedRecipe == null || be.SelectedRecipe.RecipeId != recipe.RecipeId) continue;
                        string own = be.SelectedRecipe.Output?.ResolvedItemstack == null ? null
                            : ClayColourOf(be.SelectedRecipe.Output.ResolvedItemstack.Collectible.Code.Path, be);
                        if (colour != null && own != null && own != colour) continue;
                        string who;
                        if (FormingNow.TryGetValue(P(c), out who) && who != botName) continue;
                        if (WorkBlocked(c, forPlayer) != null) continue;
                        double d = dx * dx + dz * dz + dy * dy * 4;
                        if (d < bestD)
                        {
                            bestD = d;
                            best = c;
                        }
                    }
            return best;
        }

        /// <summary>
        /// `clayforms` r= (24, at most 40) x= z= (else around the bot): the begun clay forms standing there, as a player
        /// sees them by the store — what each makes (the game's tooltip), where, how much is left of it and its clay.
        /// </summary>
        string ClayFormsOrder(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int r = Math.Max(1, Math.Min(40, (int?)o["r"] ?? 24));
            BlockPos c0;
            if (o["x"] != null && o["z"] != null)
                c0 = new BlockPos((int)o["x"], (int?)o["y"] ?? (bot != null ? (int)bot.ServerPos.Y : sapi.World.SeaLevel), (int)o["z"], 0);
            else
            {
                NeedBot();
                c0 = bot.ServerPos.AsBlockPos;
            }
            var found = new List<string>();
            int n = 0;
            bool unloaded = false;          // land not loaded reads as air: «none» there is not «none» (17.11 review, e156)
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                    for (int dy = -8; dy <= 8; dy++)
                    {
                        var c = new BlockPos(c0.X + dx, c0.Y + dy, c0.Z + dz, 0);
                        if (dy == -8 && ba.GetChunkAtBlockPos(c) == null) unloaded = true;
                        if (!(ba.GetBlock(c, BlockLayersAccess.Solid) is BlockClayForm)) continue;
                        var be = ba.GetBlockEntity(c) as BlockEntityClayForm;
                        n++;
                        if (found.Count >= 24) continue;
                        if (be?.SelectedRecipe?.Output?.ResolvedItemstack == null)
                        {
                            found.Add("a clay form with no recipe chosen at " + P(c));
                            continue;
                        }
                        ClayFormingRecipe rc = be.SelectedRecipe;
                        string code = rc.Output.ResolvedItemstack.Collectible.Code.Path;
                        int add, rem;
                        VoxelsLeft(be, rc, out add, out rem);
                        string who;
                        FormingNow.TryGetValue(P(c), out who);
                        found.Add(code + " x" + rc.Output.ResolvedItemstack.StackSize + " at " + P(c) + " (voxels left " + (add + rem)
                            + ", about " + LumpsLeft(be, rc) + " clay; clay " + (ClayColourOf(code, be) ?? "?")
                            + (who != null ? "; " + who + " forms it now" : "") + ")");
                    }
            string part = unloaded ? " (part of the land round " + P(c0) + " is not loaded now: forms there are not seen)" : "";
            if (n == 0) return "no begun clay forms within " + r + " m" + part;
            return "begun clay forms within " + r + " m: " + n + (n > found.Count ? " (first " + found.Count + ")" : "") + ": " + string.Join("; ", found.ToArray()) + part;
        }

        /// <summary>The begun clay forms within r of c0 (8 up and down), nearest first, as words a refusal of `form
        /// resume=true` ends with: what each makes, its own cell and the clay it takes, and the order that finishes it
        /// (17.11 e167: the refusal named no form, and Марфа guessed y by the ground).</summary>
        string BegunFormsWords(BlockPos c0, int r)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var rows = new List<Tuple<double, BlockPos, string>>();
            for (int dx = -r; dx <= r; dx++)
                for (int dz = -r; dz <= r; dz++)
                    for (int dy = -8; dy <= 8; dy++)
                    {
                        var c = new BlockPos(c0.X + dx, c0.Y + dy, c0.Z + dz, 0);
                        var be = ba.GetBlockEntity(c) as BlockEntityClayForm;
                        if (be?.SelectedRecipe?.Output?.ResolvedItemstack == null) continue;
                        string code = be.SelectedRecipe.Output.ResolvedItemstack.Collectible.Code.Path, who;
                        FormingNow.TryGetValue(P(c), out who);
                        rows.Add(Tuple.Create((double)(dx * dx + dz * dz + dy * dy), c,
                            code + " at " + P(c) + " (about " + LumpsLeft(be, be.SelectedRecipe) + " clay, " + (ClayColourOf(code, be) ?? "?")
                            + (who != null ? "; " + who + " forms it now" : "") + ")"));
                    }
            if (rows.Count == 0) return "no begun clay forms within " + r + " m of " + P(c0);
            rows.Sort((a, b) => a.Item1.CompareTo(b.Item1));
            var words = new List<string>();
            for (int i = 0; i < rows.Count && i < 6; i++) words.Add(rows[i].Item3);
            BlockPos first = rows[0].Item2;
            return "begun clay forms within " + r + " m: " + string.Join("; ", words.ToArray())
                + (rows.Count > 6 ? " and " + (rows.Count - 6) + " more" : "")
                + " — finish one: form at=" + first.X + "," + first.Y + "," + first.Z + " resume=true";
        }

        /// <summary>The kind of clay (red, blue…) the bag and hands hold most of among those the thing may take by the
        /// material table — the best tier first; null when none is carried.</summary>
        string BestClayCarried(string what)
        {
            string best = null;
            int bestN = 0, bestTier = int.MaxValue;
            foreach (string code in Materials.ClayOrder)
            {
                if (!Materials.Allowed(code, what)) continue;
                string kind = code.Substring(5);
                int n = CountCarried(st => IsClay(st) && st.Collectible.Variant["type"] == kind);
                int tier = Materials.Rank(code, what);
                if (n > 0 && (tier < bestTier || (tier == bestTier && n > bestN)))
                {
                    best = kind;
                    bestN = n;
                    bestTier = tier;
                }
            }
            return best;
        }

        static readonly Dictionary<string, string> MoldRu =new Dictionary<string, string>
        {
            ["pickaxe"] = "форма кирки", ["hammer"] = "форма молота", ["axe"] = "форма топора", ["shovel"] = "форма лопаты",
            ["hoe"] = "форма мотыги", ["prospectingpick"] = "форма щупа (геологического молотка)", ["blade-falx"] = "форма лезвия фалькса",
            ["lamellae"] = "форма ламелей (броня)", ["helvehammer"] = "форма рычажного молота", ["anvil"] = "форма наковальни",
        };

        /// <summary>One choice of an ambiguous form: what= to give, its Russian name, and the metal a mold takes (by the
        /// fired mold's requiredUnits, 100 a slitok).</summary>
        string ClayChoice(string code)
        {
            const string mold = "toolmold-";
            if (!code.StartsWith(mold)) return "what=" + code;
            string tool = code.Substring(code.IndexOf("-raw-") >= 0 ? code.IndexOf("-raw-") + 5 : mold.Length);
            string ru;
            if (!MoldRu.TryGetValue(tool, out ru)) ru = "форма " + tool;
            int units = 100;
            Block fired = sapi.World.GetBlock(new AssetLocation("game:" + code.Replace("-raw-", "-fired-")));
            if (fired?.Attributes?["requiredUnits"] != null && fired.Attributes["requiredUnits"].Exists) units = fired.Attributes["requiredUnits"].AsInt(100);
            int ingots = Math.Max(1, (units + 99) / 100);
            string what = tool.Contains("-") ? tool.Substring(tool.LastIndexOf('-') + 1) : tool;
            return "what=" + what + " — " + ru + " (" + ingots + (ingots == 1 ? " слиток" : ingots < 5 ? " слитка" : " слитков")
                + (ingots >= 5 ? ", дорогая" : "") + ")";
        }

        /// <summary>A free cell next to the bot with firm ground to form or lay things on, or at=[x,y,z].</summary>
        BlockPos GroundSpot(JObject o, Block forBlock, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var at = o["at"] as JArray;
            if (at != null && at.Count >= 3) return new BlockPos((int)at[0], (int)at[1], (int)at[2], 0);
            BlockPos feet = bot.ServerPos.AsBlockPos;
            BlockPos best = null;
            double bestD = double.MaxValue;
            Vec3d ahead = bot.ServerPos.XYZ.Add(Math.Sin(bot.ServerPos.Yaw) * 1.2, 0, Math.Cos(bot.ServerPos.Yaw) * 1.2);
            for (int dx = -2; dx <= 2; dx++)
            {
                for (int dz = -2; dz <= 2; dz++)
                {
                    for (int dy = -1; dy <= 1; dy++)
                    {
                        var c = new BlockPos(feet.X + dx, feet.Y + dy, feet.Z + dz, 0);
                        if (dx == 0 && dz == 0) continue;
                        Block here = ba.GetBlock(c, BlockLayersAccess.Solid);
                        if (here.Id != 0 && here.Replaceable < 6000) continue;
                        if (ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) continue;
                        BlockPos below = c.DownCopy();
                        if (!ba.GetBlock(below).CanAttachBlockAt(ba, forBlock, below, BlockFacing.UP)) continue;
                        if (Occupied(c) || WorkBlocked(c, forPlayer) != null) continue;
                        double d = Sq(c.X + 0.5 - ahead.X) + Sq(c.Y - ahead.Y) * 4 + Sq(c.Z + 0.5 - ahead.Z);
                        if (d < bestD)
                        {
                            bestD = d;
                            best = c;
                        }
                    }
                }
            }
            return best;
        }

        /// <summary>
        /// Forms clay: what=bowl (crucible, ingotmold, claypot, axe, shingle..., or an exact output code), qty=4 for the
        /// four-at-once recipes, n= how many times, clay=blue|fire|red (else the clay in the bag), at=[x,y,z] (else next
        /// to the bot). The finished pieces are picked up unless keep=true (they stay on the ground for a kiln).
        /// </summary>
        IEnumerable<object> FormSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string what = (string)o["what"];
            int? qty = (int?)o["qty"];
            int times = Math.Max(1, Math.Min(32, (int?)o["n"] ?? 1));
            bool keep = (bool?)o["keep"] ?? false;
            string color = (string)o["clay"];
            string forPlayer = ForPlayer(o);
            // resume=true at=[x,y,z]: the begun form there finished by its own recipe (an order broken off, then given back
            // by the mod's queue or by the resident's memory of its workpieces — clayforms.py, 16.11 «Проба»: 8 begun forms
            // stood by Зарево's store, each left by an order that replaced the forming and never came back to).
            BlockPos resumeAt = null;
            ClayFormingRecipe resumeRecipe = null;
            if ((bool?)o["resume"] ?? false)
            {
                // The form's cell as at=[x,y,z], "x,y,z", or x= y= z= (17.11 e167 «Проба»: the resident's at= reaches the
                // body as x= y= z= — brains.py — and every `form resume=true` of Марфа and Василиса was refused «needs at=»).
                if (o["at"] == null && o["x"] != null && o["y"] != null && o["z"] != null)
                    o["at"] = new JArray((int)o["x"], (int)o["y"], (int)o["z"]);
                resumeAt = o["at"] == null || (o["at"] is JArray ja0 && ja0.Count < 3) ? null : SpotArg(o["at"]);
                if (resumeAt == null)
                    throw new TaskFail("resume=true needs at=x,y,z of the begun clay form's own cell; " + BegunFormsWords(bot.ServerPos.AsBlockPos, 8));
                // Land not loaded is no proof the form is gone (the village's memory forgets on «no begun clay form at»)
                if (ba.GetChunkAtBlockPos(resumeAt) == null)
                    throw new TaskFail("the land at " + P(resumeAt) + " is not loaded now: walk nearer, then form at=" + resumeAt.X + "," + resumeAt.Y + "," + resumeAt.Z + " resume=true");
                // A cell above or below the form in its column (the ground under it, a step up): the form there (e167:
                // Марфа tried y=107 and 109 at 48757 60696, the form stood at 112).
                if (!(ba.GetBlockEntity(resumeAt) is BlockEntityClayForm))
                    for (int dy = 1; dy <= 4; dy++)
                    {
                        BlockPos up = resumeAt.UpCopy(dy), down = resumeAt.DownCopy(dy);
                        if (ba.GetBlockEntity(up) is BlockEntityClayForm) { resumeAt = up; break; }
                        if (ba.GetBlockEntity(down) is BlockEntityClayForm) { resumeAt = down; break; }
                    }
                o["at"] = new JArray(resumeAt.X, resumeAt.Y, resumeAt.Z);
                var rbe = ba.GetBlockEntity(resumeAt) as BlockEntityClayForm;
                if (rbe == null || rbe.SelectedRecipe == null || rbe.SelectedRecipe.Output?.ResolvedItemstack == null)
                {
                    // Given back after a pause and someone finished it meanwhile: the rounds left, if any, go on.
                    if (!((bool?)o["resumed"] ?? false) || times <= 1 || string.IsNullOrEmpty(what))
                    {
                        if ((bool?)o["resumed"] ?? false)
                        {
                            job.Status = "nothing left to finish: the clay form at " + P(resumeAt) + " is gone (finished or broken meanwhile)";
                            yield break;
                        }
                        throw new TaskFail("no begun clay form at " + P(resumeAt) + " any more (finished or broken); " + BegunFormsWords(resumeAt, 8));
                    }
                    times--;
                    o.Remove("at");
                    resumeAt = null;
                }
                else
                {
                    resumeRecipe = rbe.SelectedRecipe;
                    string outCode = resumeRecipe.Output.ResolvedItemstack.Collectible.Code.Path;
                    if (string.IsNullOrEmpty(what)) what = outCode;
                    color = ClayColourOf(outCode, rbe) ?? color;          // the form's own clay, whatever clay= said
                }
            }
            if (string.IsNullOrEmpty(what)) throw new TaskFail("what to form? what=bowl, crucible, ingotmold, claypot, axe...");
            what = what.ToLowerInvariant();
            // The clay by the material table (Materials.cs, 15.11: bowls, molds and crucibles had been formed of
            // the rare fire clay while red and blue lay in the stores): none named — the oven's fire clay, else the bag's
            // red or blue (most of it), else red or blue gathered within 16 m; fire clay for an ordinary thing only when
            // clay=fire is given (the Python side's last resort, materials.form_order).
            if (color == null && Materials.FireClayOnlyFor(what)) color = "fire";
            if (color == null) color = BestClayCarried(what);
            System.Func<ItemStack, bool> clayMatch = st => IsClay(st)
                && (color != null ? st.Collectible.Variant["type"] == color : Materials.Allowed(CodeOf(st), what));
            Block formBlock = sapi.World.GetBlock(new AssetLocation("game:clayform"));
            if (formBlock == null) throw new TaskFail("the game has no clay form block");
            int made = 0;
            var got = new Dictionary<string, int>();
            string formingAt = null;           // the form's cell while its voxels are worked: no second bot on it (FormingNow)
            int goneRetries = 0;               // begun forms found gone on coming up (finished by others while walking)
            try
            {
            for (int round = 0; round < times; round++)
            {
                ClayFormingRecipe recipe;
                BlockPos spot = null;
                if (round == 0 && resumeAt != null)
                {
                    spot = resumeAt;
                    recipe = resumeRecipe;
                }
                else
                {
                    // Clay at hand, and the recipe that fits it.
                    if (BagFind(clayMatch) < 0 && !(bot.RightHandItemSlot.Itemstack != null && clayMatch(bot.RightHandItemSlot.Itemstack)))
                    {
                        var some = new int[1];
                        foreach (object s in GatherSome(clayMatch, 16, some)) yield return s;
                    }
                    ItemStack sample = !bot.RightHandItemSlot.Empty && clayMatch(bot.RightHandItemSlot.Itemstack) ? bot.RightHandItemSlot.Itemstack
                        : BagFind(clayMatch) >= 0 ? bag[BagFind(clayMatch)].Itemstack : null;
                    if (sample == null && color == null && CountCarried(st => IsClay(st)) > 0)
                        throw new TaskFail((made > 0 ? "formed " + made + "; " : "") + "I have only fire clay, and it is kept for the clay oven and fire bricks: red or blue clay for "
                            + what + " (none in my bag, on the ground or in the chests within 16 m); clay=fire uses it anyway");
                    if (sample == null) throw new TaskFail((made > 0 ? "formed " + made + "; " : "") + "I have no " + (color ?? "red or blue") + " clay (none in my bag, on the ground or in the chests within 16 m)");
                    // One kind for the whole form (and the rounds after it): the next lumps of the same clay, not a mix.
                    if (color == null) color = sample.Collectible.Variant["type"];
                    string why;
                    recipe = ClayRecipeFor(what, qty, sample, out why);
                    if (recipe == null) throw new TaskFail(why);
                    // A begun piece of the same thing within a few steps (own, a neighbour's left one) is finished first, as a
                    // player would, not a new one put beside it (16.11 «Проба»: Путята's five crocks and vessels by the store).
                    if (o["at"] == null) spot = BegunFormNear(recipe, forPlayer, color);
                }
                var begun = spot == null ? null : ba.GetBlockEntity(spot) as BlockEntityClayForm;
                int lumps;
                if (begun != null && begun.SelectedRecipe != null && begun.SelectedRecipe.RecipeId == recipe.RecipeId) lumps = LumpsLeft(begun, recipe);
                else
                {
                    begun = null;
                    int voxels = 0;
                    for (int x = 0; x < 16; x++) for (int y = 0; y < 16; y++) for (int z = 0; z < 16; z++) if (recipe.Voxels[x, y, z]) voxels++;
                    lumps = Math.Max(1, (int)Math.Ceiling((voxels - 64) / 25.0)) + 1;
                }
                if (lumps > 0 && CountCarried(clayMatch) < lumps)
                {
                    var some = new int[1];
                    foreach (object s in GatherSome(clayMatch, lumps - CountCarried(clayMatch), some)) yield return s;
                    if (begun != null ? CountCarried(clayMatch) == 0 : CountCarried(clayMatch) < lumps - 1)
                        throw new TaskFail((made > 0 ? "formed " + made + "; " : "") + recipe.Output.ResolvedItemstack.Collectible.Code.ToShortString()
                            + (begun != null ? " begun at " + P(spot) + " takes about " + lumps + " more clay (" + color + "), I have none (bag, ground, chests within 16 m)"
                                : " takes about " + lumps + " clay, I have " + CountCarried(clayMatch)));
                }
                if (spot == null) spot = GroundSpot(o, formBlock, forPlayer);
                if (spot == null) throw new TaskFail("no free spot with firm ground next to me to form clay on");
                string blocked = WorkBlocked(spot, forPlayer);
                if (blocked != null) throw new TaskFail(blocked);
                string other;
                if (FormingNow.TryGetValue(P(spot), out other) && other != botName)
                    throw new TaskFail(other + " is forming the clay at " + P(spot) + " now");
                foreach (object s in ReachFor(spot)) yield return s;
                // The walk takes time, and the world goes on meanwhile: the begun form may be finished and taken by another
                // resident, or someone may be forming on the cell now (24.11 «Тест-100» run 2: a resident walked 100 s to a
                // bowl 7 voxels short, a neighbour finished it meanwhile, a fresh form was put on the empty cell with an
                // empty hand — NullReferenceException in the game's PutClay). Looked at again as a player would on coming up.
                if (FormingNow.TryGetValue(P(spot), out other) && other != botName)
                    throw new TaskFail((made > 0 ? "formed " + made + "; " : "") + other + " is forming the clay at " + P(spot) + " now");
                if (begun != null)
                {
                    var still = ba.GetBlockEntity(spot) as BlockEntityClayForm;
                    if (still == null || still.SelectedRecipe == null || still.SelectedRecipe.RecipeId != recipe.RecipeId)
                    {
                        bool wasResume = round == 0 && resumeAt != null;
                        if (wasResume)
                        {
                            o.Remove("at");
                            resumeAt = null;
                        }
                        if (wasResume && times - round <= 1)
                        {
                            job.Status = "nothing left to finish: the clay form at " + P(spot) + " is gone (someone finished or broke it while I walked there)";
                            yield break;
                        }
                        if (++goneRetries > 3)
                            throw new TaskFail((made > 0 ? "formed " + made + "; " : "") + "the begun clay forms I walked to were gone each time (finished by others); the last at " + P(spot));
                        round--;            // this round again: a new piece of my own clay (its clay checks above), not this cell
                        continue;
                    }
                }
                // Shift + right click with clay: the form, a first slab of it and 25 voxels to work with.
                if (!Equip(clayMatch) && (begun == null || lumps > 0)) throw new TaskFail("no hand free for the clay");
                // A new form is begun only with clay in the hand (the game takes its kind from it), never with an empty hand.
                var onCell = ba.GetBlockEntity(spot) as BlockEntityClayForm;
                if ((onCell == null || onCell.SelectedRecipe == null) && (bot.RightHandItemSlot.Empty || !clayMatch(bot.RightHandItemSlot.Itemstack)))
                    throw new TaskFail((made > 0 ? "formed " + made + "; " : "") + "no " + (color ?? "red or blue") + " clay in my hand to begin a clay form at " + P(spot)
                        + " (none in my bag, on the ground or in the chests within 16 m)");
                ReleaseForming(formingAt);
                FormingNow[P(spot)] = botName;
                formingAt = P(spot);
                o["_formAt"] = new JArray(spot.X, spot.Y, spot.Z);         // a pause gives this one back (Jobs.cs Resumption)
                o["_resumeN"] = times - round;
                Block there = ba.GetBlock(spot, BlockLayersAccess.Solid);
                if (there.Id != 0 && !(there is BlockClayForm)) ba.SetBlock(0, spot);
                if (!(ba.GetBlock(spot, BlockLayersAccess.Solid) is BlockClayForm)) ba.SetBlock(formBlock.BlockId, spot);
                var be = ba.GetBlockEntity(spot) as BlockEntityClayForm;
                if (be == null) throw new TaskFail("could not start a clay form at " + P(spot));
                FaceTowards(new Vec3d(spot.X + 0.5, spot.Y, spot.Z + 0.5));
                if (be.SelectedRecipe == null)
                {
                    be.PutClay(bot.RightHandItemSlot);
                    SyncGear();
                }
                if (be.SelectedRecipe == null || be.SelectedRecipe.RecipeId != recipe.RecipeId) SetClayRecipe.Invoke(be, new object[] { recipe.RecipeId });
                be.MarkDirty(true);
                Progress("forming " + recipe.Output.ResolvedItemstack.Collectible.Code.ToShortString() + " x" + recipe.Output.ResolvedItemstack.StackSize + " at " + P(spot)
                    + (begun != null ? " (finishing a begun one, about " + lumps + " clay more)" : ""));
                // Layer by layer: what is too much first (it gives clay back), then what is missing, a few voxels a click.
                string stop = null;
                for (int layer = 0; layer < 16 && stop == null; layer++)
                {
                    var rem = new List<int>();
                    var add = new List<int>();
                    for (int x = 0; x < 16; x++)
                    {
                        for (int z = 0; z < 16; z++)
                        {
                            bool want = recipe.Voxels[x, layer, z], has = be.Voxels[x, layer, z];
                            if (has && !want) rem.Add(x * 16 + z);
                            else if (want && !has) add.Add(x * 16 + z);
                        }
                    }
                    for (int pass = 0; pass < 2 && stop == null; pass++)
                    {
                        List<int> work = pass == 0 ? rem : add;
                        for (int i = 0; i < work.Count && stop == null; i += 9)
                        {
                            int k = Math.Min(9, work.Count - i);
                            if (pass == 1)
                            {
                                while (be.AvailableVoxels < k)
                                {
                                    ItemSlot hand = bot.RightHandItemSlot;
                                    if ((hand.Empty || !clayMatch(hand.Itemstack)) && !Equip(clayMatch))
                                    {
                                        stop = "I ran out of clay half way (the form stays: more clay and the same order finish it)";
                                        break;
                                    }
                                    be.PutClay(bot.RightHandItemSlot);
                                    SyncGear();
                                }
                                if (stop != null) break;
                            }
                            for (int j = i; j < i + k; j++)
                            {
                                int x = work[j] / 16, z = work[j] % 16;
                                be.Voxels[x, layer, z] = pass == 1;
                                be.AvailableVoxels += pass == 1 ? -1 : 1;
                            }
                            PlayAnim("knap");
                            sapi.World.PlaySoundAt(ClayFormSound, spot, 0, null);
                            ClayRegen.Invoke(be, null);
                            be.MarkDirty(true);
                            yield return 0.3;
                        }
                    }
                }
                StopAnim("knap");
                if (stop != null) throw new TaskFail((made > 0 ? "formed " + made + "; " : "") + stop);
                be.CheckIfFinished(null, 0);
                if (ba.GetBlock(spot) is BlockClayForm) throw new TaskFail("the form at " + P(spot) + " does not match the recipe yet");
                made++;
                // The piece lies there now (ground storage), or is a block of its own (an oven).
                var gs = ba.GetBlockEntity(spot) as BlockEntityGroundStorage;
                if (gs != null)
                {
                    for (int i = 0; i < gs.Inventory.Count; i++)
                    {
                        if (gs.Inventory[i].Empty) continue;
                        string c = CodeOf(gs.Inventory[i]);
                        int n0;
                        got.TryGetValue(c, out n0);
                        got[c] = n0 + gs.Inventory[i].StackSize;
                    }
                    if (!keep)
                    {
                        PlayAnim("interactstatic");
                        yield return 0.4;
                        StopAnim("interactstatic");
                        for (int i = 0; i < gs.Inventory.Count; i++)
                        {
                            if (gs.Inventory[i].Empty) continue;
                            ItemStack rest = PutInBag(gs.Inventory[i].TakeOutWhole());
                            if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(spot.X + 0.5, spot.Y + 0.3, spot.Z + 0.5));
                        }
                        ba.SetBlock(0, spot);
                    }
                }
                ReleaseForming(formingAt);
                formingAt = null;
                if (round == 0 && resumeAt != null)
                {
                    // The begun one is done: the rounds after it are new pieces, not on its cell (review of 5fe507ab).
                    o.Remove("at");
                    resumeAt = null;
                }
            }
            }
            finally
            {
                ReleaseForming(formingAt);
            }
            var list = new List<string>();
            foreach (KeyValuePair<string, int> kv in got) list.Add(kv.Key + " x" + kv.Value);
            job.Status = "formed " + string.Join(", ", list.ToArray()) + (keep ? " (left on the ground)" : "") + "; " + CarriedText();
        }

        // ---- pit kiln ----

        Block pitKiln;
        string pitSwapNote;             // a pit named by at= was swapped for another: said in the result (16.11 review)
        Block PitKilnBlock => pitKiln ?? (pitKiln = sapi.World.GetBlock(new AssetLocation("game:pitkiln")));

        /// <summary>Fired in a pit kiln: a raw clay piece, bricks...</summary>
        static bool Fireable(ItemStack st)
        {
            CombustibleProperties cp = st == null ? null : st.Collectible.CombustibleProps;
            return cp != null && cp.SmeltingType == EnumSmeltType.Fire && cp.SmeltedStack != null && LayProps(st) != null;
        }

        /// <summary>Why a pit kiln cannot stand in this cell (null if it can): firm, non-flammable sides and floor, no water, open above.</summary>
        string PitProblem(BlockPos c)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            if (ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) return "water in it";
            foreach (BlockFacing f in new[] { BlockFacing.NORTH, BlockFacing.EAST, BlockFacing.SOUTH, BlockFacing.WEST, BlockFacing.DOWN })
            {
                BlockPos n = c.AddCopy(f);
                Block b = ba.GetBlock(n);
                if (!b.CanAttachBlockAt(ba, PitKilnBlock, n, f.Opposite)) return "its " + f.Code + " side is open";
                if (b.GetCombustibleProperties(sapi.World, null, n) != null) return "its " + f.Code + " side would burn (" + b.Code.ToShortString() + ")";
            }
            if (ba.GetBlock(c.UpCopy()).Replaceable < 6000) return "something is right above it";
            return null;
        }

        /// <summary>
        /// A roof over the kiln's fire (the cell above the pit): the game puts a pit kiln out in rain or snow only when
        /// they reach that cell (BEBehaviorBurning, by the rain map).
        /// </summary>
        bool Sheltered(BlockPos pit) => sapi.World.BlockAccessor.GetRainMapHeightAt(pit.X, pit.Z) > pit.Y + 1;

        /// <summary>
        /// One block of earth (or cobblestone, rock) two cells over the pit — pit, air (the fire's cell), the block: the rain
        /// map stands over the fire and rain or snow puts it out no more (07.11, «Железный Брод» №48: Лада's storage
        /// vessels twice unfired, «no kiln here now: rain…», the elder's goal closed). The bag's block first; none — one dug
        /// from the ground near. why[0]: what went wrong, when the roof is not up.
        /// </summary>
        static bool RoofingCode(string path) => path.StartsWith("soil-") || path.StartsWith("cobblestone-") || path.StartsWith("rock-")
            || path.StartsWith("mudbrick-") || path.StartsWith("stonebricks-");

        /// <summary>The nearest soil on top of the ground (open above or under grass, a flower, snow) in r of the pit, not the
        /// pit's own sides (two cells round it), not a block entity (farmland); null — none.</summary>
        BlockPos TopSoilNear(BlockPos pit, int r, HashSet<long> skip = null)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos best = null;
            double bestD = double.MaxValue;
            var pos = new BlockPos(0, 0, 0, 0);
            for (int x = pit.X - r; x <= pit.X + r; x++)
            {
                for (int z = pit.Z - r; z <= pit.Z + r; z++)
                {
                    if (Math.Abs(x - pit.X) <= 2 && Math.Abs(z - pit.Z) <= 2) continue;
                    for (int y = pit.Y + 4; y >= pit.Y - 4; y--)
                    {
                        pos.Set(x, y, z);
                        Block b = ba.GetBlock(pos, BlockLayersAccess.Solid);
                        if (b == null || b.Id == 0 || b.Replaceable >= 6000 || IsClearablePlant(b)) continue;       // air, grass: lower
                        if (b.BlockMaterial == EnumBlockMaterial.Soil && b.EntityClass == null
                            && ba.GetBlock(pos.UpCopy(), BlockLayersAccess.Fluid).Id == 0 && (skip == null || !skip.Contains(Key(pos))))
                        {
                            double d = Sq(x - pit.X) + Sq(z - pit.Z) + Sq(y - pit.Y);
                            if (d < bestD) { bestD = d; best = pos.Copy(); }
                        }
                        break;                                                                              // the top found
                    }
                }
            }
            return best;
        }

        static bool RoofingStack(ItemStack st) => st != null && st.Class == EnumItemClass.Block && RoofingCode(st.Collectible.Code.Path);

        /// <summary>
        /// Earth, cobblestone or rock blocks for the pit (a roof, a missing side): the bag's, else dug from the top of the
        /// ground near. A cell the dig did not get (down a hole the village dug, no way to it — «Житница» №82 again: the ground
        /// round the core's kiln dug out two deep, the same unreachable cell tried every time): not tried again, the next one.
        /// why[0] says what was short, when fewer than need are carried after it.
        /// </summary>
        IEnumerable<object> GatherRoofing(BlockPos pit, int need, string forWhat, string[] why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var tried = new HashSet<long>();
            string full = null;
            for (int tries = 0; tries < need + 8 && CountCarried(RoofingStack) < need && full == null; tries++)
            {
                // The top of the ground of each column round the pit, the nearest first — not FindBlocks' nearest soil: those
                // are the buried ones under the bot and the pit, all refused as not on top (09.11 «Житница» №82: Весна's
                // and Лада's roofs «no more ground to dig near» in a village all of soil, failing in a second, nothing dug)
                BlockPos from = TopSoilNear(pit, 8, tried);
                if (from == null) break;
                int had = CountCarried(RoofingStack);
                // The whole `dig` (its drop taken up into the bag, as DigSkill does), not the bare DigBlock
                var digCells = new JArray();
                digCells.Add(new JArray(from.X, from.Y, from.Z));
                string before0 = job.Status;
                IEnumerator<object> dig = DigSkill(new JObject { ["cells"] = digCells, ["want"] = true }).GetEnumerator();   // (its earth kept: №81)
                while (true)
                {
                    try
                    {
                        if (!dig.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        if (f.Message.Contains("my bag is full")) full = "my bag is full";
                        break;
                    }
                    yield return dig.Current;
                }
                job.Status = before0;
                Block left = ba.GetBlock(from, BlockLayersAccess.Solid);
                if (left != null && left.Id != 0 && left.BlockMaterial == EnumBlockMaterial.Soil) tried.Add(Key(from));
                else if (CountCarried(RoofingStack) <= had && FreeSlots() == 0) full = "my bag is full";    // dug, nothing came in
            }
            if (CountCarried(RoofingStack) < need)
            {
                why[0] = "earth, cobblestone or rock for " + need + " block(s) " + forWhat + ": " + CountCarried(RoofingStack) + " in my bag, "
                    + (full != null ? full + " — no room for the earth (make room first)" : tried.Count > 0 ? "the ground near not to be got at (" + tried.Count + " tried)" : "no more ground to dig near");
            }
        }

        /// <summary>
        /// A pit whose side the game would not take for a kiln (14.11 «Проба», Зарево, Забава: the kiln at 47826 110 61013 was
        /// built, the pieces and fuel in, and «built but would not light» sixteen times over — its west side, 47825 110 61013, was air
        /// by then: BlockEntityPitKiln.CanIgnite wants every side and the floor held by a block that carries, none that burns). An
        /// open side is closed with a block of earth, as a player puts one back; one that would burn, or the water in it, or
        /// something right above it, cannot be mended here: said. null — the pit is sound (or mended); else what is wrong.
        /// </summary>
        IEnumerable<object> SealPit(BlockPos pit, string[] problem)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var cells = new List<BlockPos>();
            foreach (BlockFacing f in new[] { BlockFacing.NORTH, BlockFacing.EAST, BlockFacing.SOUTH, BlockFacing.WEST, BlockFacing.DOWN })
            {
                BlockPos n = pit.AddCopy(f);
                Block b = ba.GetBlock(n);
                if (b.CanAttachBlockAt(ba, PitKilnBlock, n, f.Opposite)) continue;
                if (b.Replaceable < 6000) continue;                      // a block there that cannot carry it: not for earth to mend
                cells.Add(n);
            }
            problem[0] = PitProblem(pit);
            if (cells.Count == 0 || problem[0] == null) yield break;
            // A side cell over a hole, nothing round it to set a block against (26.11 «Тест-100» e8: Вышата's kiln at 64245 126
            // 63598, its east side 64246 126 63598 over a dug trench — «placed 0 of 1 (nothing to set … against yet)» seven
            // times, 27 stones in the bag): as a player fills the hole under it first, from its floor up — the column below
            // it, down to firm ground (3 cells at most), earth too, bottom first.
            var under = new List<BlockPos>();
            foreach (BlockPos n in cells)
            {
                if (HasFace(n)) continue;
                var col = new List<BlockPos>();
                BlockPos m = n.DownCopy();
                while (col.Count < 3 && !m.Equals(pit) && ba.GetBlock(m, BlockLayersAccess.Solid).Replaceable >= 6000
                       && ba.GetBlock(m, BlockLayersAccess.Fluid).Id == 0)
                {
                    col.Add(m.Copy());
                    m = m.DownCopy();
                }
                if (col.Count == 0 || ba.GetBlock(m, BlockLayersAccess.Solid).Replaceable >= 6000) continue;   // no floor in reach: told by the place
                for (int i = col.Count - 1; i >= 0; i--) if (!under.Exists(c => c.Equals(col[i]))) under.Add(col[i]);
            }
            if (under.Count > 0) { under.AddRange(cells); cells = under; }
            var why = new string[1];
            foreach (object s in GatherRoofing(pit, cells.Count, "for the open side(s) of the pit", why)) yield return s;
            if (CountCarried(RoofingStack) < cells.Count) { problem[0] += " (could not close it: " + why[0] + ")"; yield break; }
            // From the hands too, where CountCarried counted them (15.11 «Проба» 14:47: the earth in a hand, none in the bag —
            // no codes, codes[-1], «job seq crashed: ArgumentOutOfRangeException» in FinishKiln).
            var codes = new List<string>();
            foreach (ItemSlot sl in CarriedSlots())
            {
                ItemStack st = sl?.Itemstack;
                if (st == null || !RoofingStack(st)) continue;
                for (int k = 0; k < st.StackSize && codes.Count < cells.Count; k++) codes.Add(st.Collectible.Code.Path);
            }
            if (codes.Count == 0) { problem[0] += " (could not close it: no earth to hand)"; yield break; }
            var put = new JArray();
            for (int i = 0; i < cells.Count; i++) put.Add(new JArray(cells[i].X, cells[i].Y, cells[i].Z, codes[Math.Min(i, codes.Count - 1)]));
            string before = job.Status;
            IEnumerator<object> go = PlaceSkill(new JObject { ["cells"] = put }).GetEnumerator();
            string placeFail = null;
            while (true)
            {
                try
                {
                    if (!go.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    placeFail = f.Message;
                    break;
                }
                yield return go.Current;
            }
            job.Status = before;
            problem[0] = PitProblem(pit);
            if (problem[0] == null) Progress("closed the open side of the pit at " + P(pit) + " with earth (" + cells.Count + " block(s)): the kiln can be lit");
            else if (placeFail != null) problem[0] += " (closing it failed: " + placeFail + ")";
        }

        /// <summary>A face next to p a block can be set against, as PlaceSkill asks («nothing to set … against yet»).</summary>
        bool HasFace(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                Block nb = ba.GetBlock(p.AddCopy(f), BlockLayersAccess.Solid);
                if (nb.Id != 0 && nb.Replaceable < 6000) return true;
            }
            return false;
        }

        /// <summary>Why a built kiln does not light, in the game's own terms (CanIgnite: complete, a sound pit, not burning already).</summary>
        string WhyNotLit(BlockEntityPitKiln kiln, BlockPos pit)
        {
            if (!kiln.IsComplete) return "its building is not finished (stage " + (int)KilnStage.GetValue(kiln) + " of " + ((KilnStages.GetValue(kiln) as BuildStage[])?.Length ?? 0) + ")";
            string pp = PitProblem(pit);
            if (pp != null) return "the pit is not sound: " + pp;
            if (kiln.Lit) return "it is lit already";
            var burning = kiln.GetBehavior<BEBehaviorBurning>();
            if (burning != null && burning.IsBurning) return "the game still has a fire in it from before (burning, not lit: it has to burn out)";
            return "the game gave no reason (complete, sound, not burning, and the light did not take): a pit kiln lights only from a torch or firestarter on it";
        }

        IEnumerable<object> RoofPit(BlockPos pit, string[] why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos top = pit.UpCopy(2);
            if (ba.GetBlock(pit.UpCopy(), BlockLayersAccess.Solid).Replaceable < 6000) { why[0] = "the cell over the pit is taken"; yield break; }
            if (ba.GetBlock(top, BlockLayersAccess.Solid).Replaceable < 6000) { why[0] = "a block over it already"; yield break; }
            System.Func<ItemStack, bool> roofing = st => st != null && st.Class == EnumItemClass.Block
                && RoofingCode(st.Collectible.Code.Path);
            // A block is set against another, as a player sets it: nothing round the roof's cell — a post of two beside the
            // fire's cell, on the ground by the pit, first (07.11 stand: «nothing to set … against yet» over a pit in the open).
            var plan = new List<BlockPos>();
            bool held = false;
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                if (f == BlockFacing.DOWN) continue;
                if (ba.GetBlock(top.AddCopy(f), BlockLayersAccess.Solid).Replaceable < 6000) { held = true; break; }
            }
            if (!held)
            {
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos low = pit.UpCopy().AddCopy(f), high = top.AddCopy(f);
                    if (ba.GetBlock(low.DownCopy(), BlockLayersAccess.Solid).Replaceable >= 6000) continue;     // no ground under it
                    if (ba.GetBlock(low, BlockLayersAccess.Solid).Replaceable < 6000 || ba.GetBlock(high, BlockLayersAccess.Solid).Replaceable < 6000) continue;
                    plan.Add(low);
                    plan.Add(high);
                    break;
                }
                if (plan.Count == 0) { why[0] = "nothing beside the pit to set a roof against"; yield break; }
            }
            plan.Add(top);
            // Blocks enough: the bag's, else dug from the top of the ground near (not the pit's own sides: they hold the kiln).
            foreach (object s in GatherRoofing(pit, plan.Count, "over the pit", why)) yield return s;
            if (CountCarried(roofing) < plan.Count) yield break;
            // Each cell its own code of what the bag holds (soil of two kinds: one kind ran out at the third block, 07.11 stand)
            var codes = new List<string>();
            foreach (ItemSlot sl in CarriedSlots())         // the hands too, as CountCarried (SealPit, 15.11)
            {
                ItemStack st = sl?.Itemstack;
                if (st == null || !roofing(st)) continue;
                for (int k = 0; k < st.StackSize && codes.Count < plan.Count; k++) codes.Add(st.Collectible.Code.Path);
            }
            if (codes.Count == 0) { why[0] = "no blocks to hand for the roof"; yield break; }
            var roofCells = new JArray();
            for (int i = 0; i < plan.Count; i++)
                roofCells.Add(new JArray(plan[i].X, plan[i].Y, plan[i].Z, codes[Math.Min(i, codes.Count - 1)]));     // (new JArray(JArray) would copy, not nest)
            var o = new JObject { ["cells"] = roofCells };
            string before = job.Status;
            IEnumerator<object> go = PlaceSkill(o).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!go.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    why[0] = f.Message;
                    break;
                }
                yield return go.Current;
            }
            if (WetSky(pit) == null) Progress("a block of " + codes[codes.Count - 1] + " over the pit at " + P(top) + (plan.Count > 1 ? " (on a post of two beside it)" : "") + ": the rain keeps off the kiln");
            else if (why[0] == null) why[0] = job.Status;
            job.Status = before;
        }

        /// <summary>Why a kiln at this pit would go out the moment it is lit (rain or snow falling on its fire), or null.</summary>
        string WetSky(BlockPos pit) => Raining(pit.UpCopy()) ? "rain or snow falls on it (open to the sky)" : null;

        /// <summary>
        /// A pit for a kiln near the bot: an empty one, else a cell of ground that becomes one once dug out. One under a
        /// roof is taken first; while rain or snow falls, only such (15.10 Добрыня's kiln in the open went out on every
        /// lighting in the snow). wet: open pits were passed over for the weather.
        /// </summary>
        BlockPos FindPit(int r, string forPlayer, out bool dig, out bool wet, bool anyWeather = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos feet = bot.ServerPos.AsBlockPos;
            BlockPos best = null;
            double bestD = double.MaxValue;
            dig = false;
            wet = false;
            for (int dx = -r; dx <= r; dx++)
            {
                for (int dz = -r; dz <= r; dz++)
                {
                    for (int dy = -3; dy <= 1; dy++)
                    {
                        var c = new BlockPos(feet.X + dx, feet.Y + dy, feet.Z + dz, 0);
                        Block b = ba.GetBlock(c, BlockLayersAccess.Solid);
                        bool open = b.Id == 0 || b.Replaceable >= 6000;
                        bool ground = !open && b.BlockMaterial == EnumBlockMaterial.Soil && b.EntityClass == null && ba.GetBlock(c.UpCopy()).Replaceable >= 6000;
                        if (!open && !ground) continue;
                        if (Occupied(c) || WorkBlocked(c, forPlayer) != null || PitProblem(c) != null || KilnInTheWay(c) != null) continue;
                        bool roof = Sheltered(c);
                        if (!roof && !anyWeather && WetSky(c) != null)
                        {
                            wet = true;
                            continue;
                        }
                        // A ready pit beats digging one: count it as much nearer; a roofed one beats both.
                        double d = Sq(c.X + 0.5 - bot.ServerPos.X) + Sq(c.Y - bot.ServerPos.Y) + Sq(c.Z + 0.5 - bot.ServerPos.Z) + (ground ? 20 : 0) - (roof ? 40 : 0);
                        // Nothing near it the fire would spread to (a berry bush, a sapling, a log wall): such a pit would
                        // not be lit (ClearAroundKiln), and Добрыня tried the same place over and over (10.10).
                        if (d < bestD && FireRisk(c) == null)
                        {
                            bestD = d;
                            best = c;
                            dig = ground;
                        }
                    }
                }
            }
            return best;
        }

        /// <summary>
        /// What a burning pit at c would be in the way of, or null: a store (chest, basket, vessel, a pile on the ground), a
        /// fire, a door, a bed within 3 cells across — where people walk up and stand (07.11 «Брод» №40: the kiln dug at the
        /// cellar's door by the stores, its pit on the way in — Будимир fell into it, 17.7 → 6.6; №11 26.10 the same).
        /// </summary>
        string KilnInTheWay(BlockPos c)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int dx = -3; dx <= 3; dx++)
                for (int dz = -3; dz <= 3; dz++)
                    for (int dy = -3; dy <= 3; dy++)
                    {
                        if (dx == 0 && dz == 0 && dy == 0) continue;
                        var p = new BlockPos(c.X + dx, c.Y + dy, c.Z + dz, 0);
                        BlockEntity be = ba.GetBlockEntity(p);
                        if (be is BlockEntityPitKiln) continue;
                        Block b = ba.GetBlock(p);
                        string path = b?.Code?.Path ?? "";
                        if (be is BlockEntityContainer || be is BlockEntityGroundStorage || b is BlockFirepit || path.StartsWith("door-")
                            || path.StartsWith("bed-") || path.StartsWith("trapdoor-"))
                            return path + " at " + P(p);
                    }
            return null;
        }

        /// <summary>
        /// What stands right over a pit (its fire's cell must be open): a plant, a mushroom, leaves, a snow layer or such
        /// soft thing is broken and its drop picked up, as a player clears it; a solid block, a block with an entity or one in
        /// someone's claim is left, and left[0] says what is there and why in plain words. null — it is clear.
        /// </summary>
        IEnumerable<object> ClearAbovePit(BlockPos pit, string[] left, string forPlayer = null)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos up = pit.UpCopy();
            Block ub = ba.GetBlock(up);
            left[0] = null;
            if (ub.Id == 0 || ub.Replaceable >= 6000) yield break;
            string path = ub.Code == null ? "" : ub.Code.Path;
            string what = ub.Code == null ? "a block" : ub.Code.ToShortString() + " at " + P(up);
            // Only what grows wild and is cut round a kiln anyway (ClearAroundKiln's list): a crop, a sapling, a berry bush, a
            // planted flower is someone's and stays (review 16.11)
            bool wild = path.StartsWith("tallgrass") || path.StartsWith("fern") || path.StartsWith("tallfern") || path.StartsWith("flower")
                || path.StartsWith("grass") || path.StartsWith("mushroom") || path.StartsWith("snowlayer")
                || (ub.BlockMaterial == EnumBlockMaterial.Leaves && !path.Contains("-placed"));
            if (!wild || ub.EntityClass != null) { left[0] = what + " stands over it, " + (ub.BlockMaterial == EnumBlockMaterial.Plant ? "a plant that is someone's (crop, sapling, bush): I leave it" : "a solid block I do not break"); yield break; }
            string refused = WorkBlocked(up, forPlayer ?? talkPartner) ?? BreakRefusal(up, BreakWhy.Work, forPlayer);
            if (refused != null) { left[0] = what + " stands over it, " + refused; yield break; }
            foreach (object s in ReachFor(up)) yield return s;
            FaceTowards(new Vec3d(up.X + 0.5, up.Y + 0.3, up.Z + 0.5));
            PlayAnim("interactstatic");
            yield return 0.3;
            StopAnim("interactstatic");
            ba.BreakBlock(up, null);
            var swept = new string[2];
            foreach (object s in SweepUp(new HashSet<long>(), new Vec3d(up.X + 0.5, up.Y + 0.3, up.Z + 0.5), 3, swept)) yield return s;
            Progress("cleared " + what + " off the top of the pit");
            left[0] = null;
        }

        /// <summary>
        /// What near a pit at c would stop its fire (as ClearAroundKiln judges, without risk=true): its code and place, or
        /// null. Wild grass and overhanging leaves do not count — those are cut.
        /// </summary>
        string FireRisk(BlockPos c)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int dx = -3; dx <= 3; dx++)
                for (int dz = -3; dz <= 3; dz++)
                    for (int dy = 0; dy <= 3; dy++)
                    {
                        if (dx == 0 && dz == 0 && dy == 0) continue;
                        var p = new BlockPos(c.X + dx, c.Y + dy, c.Z + dz, 0);
                        Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                        if (b.Id == 0 || b.Replaceable >= 6000 || b.BlockMaterial == EnumBlockMaterial.Leaves) continue;
                        if (b.GetCombustibleProperties(sapi.World, null, p) == null && b.BlockMaterial != EnumBlockMaterial.Plant) continue;
                        string path = b.Code.Path;
                        bool wild = b.BlockMaterial == EnumBlockMaterial.Plant && (path.StartsWith("tallgrass") || path.StartsWith("fern")
                            || path.StartsWith("tallfern") || path.StartsWith("flower") || path.StartsWith("grass"));
                        if (wild) continue;
                        return b.Code.ToShortString() + " at " + P(p);
                    }
            return null;
        }

        /// <summary>Burning things near the kiln: grass around it is cut (as a careful player does), wood or leaves stop the fire.</summary>
        IEnumerable<object> ClearAroundKiln(BlockPos c, bool risk, string[] why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int dx = -3; dx <= 3; dx++)
            {
                for (int dz = -3; dz <= 3; dz++)
                {
                    for (int dy = 0; dy <= 3; dy++)
                    {
                        if (dx == 0 && dz == 0 && dy == 0) continue;
                        var p = new BlockPos(c.X + dx, c.Y + dy, c.Z + dz, 0);
                        Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                        if (b.Id == 0 || b.GetCombustibleProperties(sapi.World, null, p) == null && b.BlockMaterial != EnumBlockMaterial.Plant && b.BlockMaterial != EnumBlockMaterial.Leaves) continue;
                        bool near = Math.Abs(dx) <= 2 && Math.Abs(dz) <= 2 && dy <= 2;
                        // Wild grass, ferns and flowers are cut; crops, saplings and bushes are someone's: those stop the fire.
                        string path = b.Code.Path;
                        bool wild = b.BlockMaterial == EnumBlockMaterial.Plant && (path.StartsWith("tallgrass") || path.StartsWith("fern")
                            || path.StartsWith("tallfern") || path.StartsWith("flower") || path.StartsWith("grass")
                            || path.StartsWith("mushroom"));     // a field mushroom is picked as a player picks it (16.11 e146)
                        // Branches hanging over the kiln (leaves, not the trunk) are broken off, as a player clears them.
                        bool branch = b.BlockMaterial == EnumBlockMaterial.Leaves && !risk;
                        if ((wild && near) || branch)
                        {
                            if (WorkBlocked(p, talkPartner) != null) continue;
                            FaceTowards(new Vec3d(p.X + 0.5, p.Y + 0.3, p.Z + 0.5));
                            PlayAnim("interactstatic");
                            yield return 0.2;
                            StopAnim("interactstatic");
                            ba.BreakBlock(p, null);
                            continue;
                        }
                        if (risk || wild || b.Replaceable >= 6000) continue;
                        if (b.BlockMaterial == EnumBlockMaterial.Wood || b.BlockMaterial == EnumBlockMaterial.Leaves || b.BlockMaterial == EnumBlockMaterial.Plant
                            || b.BlockMaterial == EnumBlockMaterial.Cloth || b.GetCombustibleProperties(sapi.World, null, p) != null)
                        {
                            why[0] = b.Code.ToShortString() + " at " + P(p) + " is too close: the fire would spread to it (risk=true to light anyway)";
                            yield break;
                        }
                    }
                }
            }
        }

        /// <summary>
        /// Fires clay in a pit kiln: what= the raw pieces (else everything fireable in the bag of the same layout, up
        /// to what one kiln holds), at=[x,y,z] the pit (else the nearest empty pit, or one dug in soil nearby),
        /// fuel=firewood|charcoal|... (else what there is). Cuts the grass around and will not light next to wood or
        /// leaves (risk=true does). take=true instead collects what a finished kiln nearby has fired.
        /// </summary>
        IEnumerable<object> KilnSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string forPlayer = ForPlayer(o);
            if ((bool?)o["take"] ?? false)
            {
                foreach (object s in KilnTake(o)) yield return s;
                yield break;
            }
            if (PitKilnBlock == null) throw new TaskFail("the game has no pit kiln");
            // A kiln started earlier (not finished, or gone out in the rain) is taken up where it was left.
            BlockPos started = null;
            var atArg = o["at"] as JArray;
            if (atArg == null && o["at"] != null)
            {
                BlockPos sp = SpotArg(o["at"]);             // "x,y,z" / "x y z" as well (27.10)
                if (sp != null) o["at"] = atArg = new JArray(sp.X, sp.Y, sp.Z);
            }
            if (atArg != null && atArg.Count >= 3)
            {
                var ap = new BlockPos((int)atArg[0], (int)atArg[1], (int)atArg[2], 0);
                if (ba.GetBlockEntity(ap) is BlockEntityPitKiln) started = ap;
            }
            else
            {
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 8, 4, b => b is BlockPitkiln, 16))
                {
                    var k0 = ba.GetBlockEntity(p) as BlockEntityPitKiln;
                    if (k0 != null && !k0.Lit)
                    {
                        started = p;
                        break;
                    }
                }
            }
            if (started != null)
            {
                foreach (object s in FinishKiln(o, started)) yield return s;
                yield break;
            }
            // A pit named, in the open, while rain or snow falls: nothing is gathered, dug or spent.
            if (atArg != null && atArg.Count >= 3)
            {
                var wp = new BlockPos((int)atArg[0], (int)atArg[1], (int)atArg[2], 0);
                if (WetSky(wp) != null)
                {
                    var roofed = new string[1];
                    foreach (object s in RoofPit(wp, roofed)) yield return s;
                }
                string wetAt = WetSky(wp);
                if (wetAt != null)
                    throw new TaskFail("no kiln at " + P(wp) + " now: " + wetAt + "; lit there it would go out at once — under a roof (two blocks above the pit) it burns in any weather, here when the sky clears");
            }
            System.Func<ItemStack, bool> named = o["what"] == null ? (st => true) : Matcher((string)o["what"]);
            System.Func<ItemStack, bool> raw = st => Fireable(st) && named(st);
            if (CountCarried(raw) == 0)
            {
                var some = new int[1];
                foreach (object s in GatherSome(raw, 4, some)) yield return s;
                if (CountCarried(raw) == 0) throw new TaskFail("nothing to fire: no raw clay pieces in my bag, on the ground or in the chests within 16 m");
            }
            // The pit.
            BlockPos pit;
            bool dig = false;
            var at = o["at"] as JArray;
            if (at != null && at.Count >= 3)
            {
                pit = new BlockPos((int)at[0], (int)at[1], (int)at[2], 0);
                Block b = ba.GetBlock(pit, BlockLayersAccess.Solid);
                dig = b.Id != 0 && b.Replaceable < 6000;
            }
            else
            {
                bool wetOpen;
                pit = FindPit(6, forPlayer, out dig, out wetOpen);
                bool wet6 = wetOpen;
                if (pit == null) pit = FindPit(10, forPlayer, out dig, out wetOpen);      // off the stores and the doors (KilnInTheWay)
                wetOpen = wetOpen || wet6;
                if (pit == null && wetOpen)
                {
                    // Rain or snow and no roofed pit: an open one, and one block over it (07.11, «Брод» №48: «хватает
                    // одного блока земли над ямой: яма — воздух — блок земли»).
                    bool w2;
                    pit = FindPit(6, forPlayer, out dig, out w2, true) ?? FindPit(10, forPlayer, out dig, out w2, true);
                    if (pit != null)
                    {
                        var roofed = new string[1];
                        foreach (object s in RoofPit(pit, roofed)) yield return s;
                        if (WetSky(pit) != null)
                            throw new TaskFail("no kiln here now: rain or snow falls on the pit at " + P(pit) + " and no roof over it went up (" + (roofed[0] ?? "?") + ")");
                    }
                }
                if (pit == null && wetOpen)
                    throw new TaskFail("no kiln here now: rain or snow falls on the open ground within 6 m and no pit there has a roof over it; a kiln lit in it would go out at once — under a roof (two blocks above the pit), or when the sky clears");
                if (pit == null) throw new TaskFail("no place for a pit kiln within 10 m: it needs firm, non-flammable ground on all four sides and below, and 3 cells off the stores, fires and doors (a burning pit is in the way there)");
            }
            string bad = WorkBlocked(pit, forPlayer) ?? PitProblem(pit);
            if (bad != null && bad.Contains("side is open") && WorkBlocked(pit, forPlayer) == null)
            {
                // An open side of a pit not yet a kiln is closed with earth, as of one built (SealPit): 15.11 «Проба», Ульяна's
                // `kiln at=47807,110,61010` «no pit kiln …: its east side is open» three times, and she told the elder she «cannot
                // lay a wall» — the body closes the side itself
                var mended = new string[1];
                foreach (object s in SealPit(pit, mended)) yield return s;
                bad = WorkBlocked(pit, forPlayer) ?? mended[0];
            }
            string aboveWhy = null;
            pitSwapNote = null;
            if (bad != null && bad.Contains("right above it") && WorkBlocked(pit, forPlayer) == null)
            {
                // Something on top of the pit: a plant, a mushroom, a snow layer — cleared as a player clears it (16.11 «Проба»,
                // e146: Лука, `kiln at=48760,111,60686` «something is right above it», and he asked the overseer what to do
                // with the pit); a solid block there — another pit, as a player picks another spot.
                var left = new string[1];
                foreach (object s in ClearAbovePit(pit, left, forPlayer)) yield return s;
                aboveWhy = left[0];
                bad = WorkBlocked(pit, forPlayer) ?? PitProblem(pit);
                if (bad != null && bad.Contains("right above it") && at != null && at.Count >= 3)
                {
                    bool dig2, wet2;
                    BlockPos alt = FindPit(6, forPlayer, out dig2, out wet2) ?? FindPit(10, forPlayer, out dig2, out wet2);
                    if (alt != null && !alt.Equals(pit))
                    {
                        Progress("the pit at " + P(pit) + ": " + (aboveWhy ?? "something stands over it") + " — another pit at " + P(alt));
                        pit = alt;
                        pitSwapNote = "the pit at " + P(new BlockPos((int)at[0], (int)at[1], (int)at[2], 0)) + " was taken (" + (aboveWhy ?? "something over it") + ") — took the pit at " + P(alt) + " instead";
                        dig = dig2;
                        bad = WorkBlocked(pit, forPlayer) ?? PitProblem(pit);
                        aboveWhy = null;
                    }
                }
            }
            if (bad != null) throw new TaskFail("no pit kiln at " + P(pit) + ": " + bad
                + (aboveWhy != null ? " — " + aboveWhy + "; kiln without at= and I choose another pit" : ""));
            if (dig)
            {
                var outcome = new string[2];
                foreach (object s in DigBlock(pit, outcome)) yield return s;
                if (ba.GetBlock(pit, BlockLayersAccess.Solid).Id != 0) throw new TaskFail("could not dig the pit at " + P(pit) + ": " + (outcome[1] ?? outcome[0] ?? "?"));
                var swept = new string[2];
                foreach (object s in SweepUp(new HashSet<long>(), new Vec3d(pit.X + 0.5, pit.Y + 0.5, pit.Z + 0.5), 3, swept)) yield return s;
            }
            // Fire safety first, then the pieces, as Shift + right click into the pit.
            var why = new string[1];
            foreach (object s in ClearAroundKiln(pit, (bool?)o["risk"] ?? false, why)) yield return s;
            if (why[0] != null) throw new TaskFail(why[0]);
            foreach (object s in ReachFor(pit)) yield return s;
            if (!Equip(raw)) throw new TaskFail("no hand free");
            ItemSlot src = bot.RightHandItemSlot;
            GroundStorageProperties props = LayProps(src.Itemstack);
            var gs = ba.GetBlockEntity(pit) as BlockEntityGroundStorage;
            if (gs == null)
            {
                ba.SetBlock(GroundStorageBlock.BlockId, pit);
                gs = ba.GetBlockEntity(pit) as BlockEntityGroundStorage;
                if (gs == null) throw new TaskFail("could not put anything into the pit");
                gs.MeshAngle = 0;
                gs.DetermineStorageProperties(src);
            }
            if (gs.StorageProps == null) throw new TaskFail(CodeOf(src) + " does not lie on the ground");
            int cap = Math.Min(LayCapacity(gs.StorageProps), Math.Max(1, gs.StorageProps.MaxFireable));
            FaceTowards(new Vec3d(pit.X + 0.5, pit.Y + 0.2, pit.Z + 0.5));
            for (int guard = 0; guard < 64 && gs.TotalStackSize < cap; guard++)
            {
                src = bot.RightHandItemSlot;
                System.Func<ItemStack, bool> sameLayout = st => raw(st) && LayProps(st).Layout == gs.StorageProps.Layout;
                if ((src.Empty || !sameLayout(src.Itemstack)) && !Equip(sameLayout)) break;
                src = bot.RightHandItemSlot;
                ItemSlot into = null;
                if (gs.StorageProps.Layout == EnumGroundStorageLayout.Stacking) into = gs.Inventory[0];
                else for (int k = 0; k < Math.Min(gs.Inventory.Count, cap) && into == null; k++) if (gs.Inventory[k].Empty) into = gs.Inventory[k];
                if (into == null) break;
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                int per = gs.StorageProps.Layout == EnumGroundStorageLayout.Stacking ? Math.Max(1, gs.BulkTransferQuantity) : 1;
                if (src.TryPutInto(sapi.World, into, Math.Min(per, cap - gs.TotalStackSize)) <= 0) break;
                src.MarkDirty();
                gs.DetermineStorageProperties(null);
                gs.MarkDirty(true);
                WallSound(gs);
                SyncGear();
            }
            SaveBag();
            if (gs.Inventory.Empty) throw new TaskFail("nothing went into the pit");
            if (!gs.OnTryCreateKiln()) throw new TaskFail("the game does not take " + CodeOf(gs.Inventory.FirstNonEmptySlot) + " for a kiln");
            // Into a kiln: the pieces stay, then grass, sticks and fuel stage by stage as the game's model lists them.
            // The ground storage may hold fewer than 4 slots (a stacking layout holds one): only the slots there are
            // (17.11 e189: «job kiln crashed: IndexOutOfRangeException» with pieces in the pit, twice at two residents)
            var keep = new ItemStack[4];
            for (int i = 0; i < 4 && i < gs.Inventory.Count; i++) keep[i] = gs.Inventory[i].Empty ? null : gs.Inventory[i].TakeOutWhole();
            float angle = gs.MeshAngle;
            ba.SetBlock(PitKilnBlock.BlockId, pit);
            var kiln = ba.GetBlockEntity(pit) as BlockEntityPitKiln;
            if (kiln == null)
            {
                for (int i = 0; i < 4; i++) if (keep[i] != null) sapi.World.SpawnItemEntity(keep[i], new Vec3d(pit.X + 0.5, pit.Y + 0.5, pit.Z + 0.5));
                throw new TaskFail("could not make a kiln at " + P(pit));
            }
            for (int i = 0; i < 4 && i < kiln.Inventory.Count; i++)
            {
                kiln.Inventory[i].Itemstack = keep[i];
                kiln.Inventory[i].MarkDirty();
            }
            kiln.MeshAngle = angle;
            kiln.DetermineBuildStages();
            kiln.DetermineStorageProperties(null);
            kiln.MarkDirty(true);
            foreach (object s in FinishKiln(o, pit)) yield return s;
        }

        string KilnContents(BlockEntityPitKiln kiln)
        {
            var contents = new List<string>();
            for (int i = 0; i < Math.Min(4, kiln.Inventory.Count); i++)
            {
                ItemStack stack = kiln.Inventory[i].Itemstack;
                if (stack != null) contents.Add(CodeOf(stack) + " x" + stack.StackSize);
            }
            return string.Join(", ", contents.ToArray());
        }

        /// <summary>A pit kiln's fuel by how dear it is (the game's pitkiln.json takes firewood, peatbrick, charcoal, coke,
        /// lignite, bituminous coal, aged firewood): peat 0, firewood 1, coal from the ground 2, charcoal and coke 3.</summary>
        static int KilnFuelRank(string path)
        {
            if (path.StartsWith("peatbrick", StringComparison.Ordinal)) return 0;
            if (path == "firewood" || path == "agedfirewood") return 1;
            if (path == "charcoal" || path == "coke") return 3;
            return 2;
        }

        /// <summary>The build stages of a kiln that has its pieces (grass, sticks, fuel), then lighting it and seeing that it burns.</summary>
        IEnumerable<object> FinishKiln(JObject o, BlockPos pit)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var kiln = ba.GetBlockEntity(pit) as BlockEntityPitKiln;
            if (kiln == null) throw new TaskFail("no kiln at " + P(pit));
            if (kiln.Lit)
            {
                double h = kiln.BurningUntilTotalHours - sapi.World.Calendar.TotalHours;
                job.Status = "the kiln at " + P(pit) + " burns already: " + N(Math.Max(0, h)) + " game hours more (about " + N(RealMinutes(Math.Max(0, h))) + " min); firing: " + KilnContents(kiln);
                yield break;
            }
            // Rain or snow on it: a block over it first (RoofPit), else neither its grass, sticks and fuel nor a lighting spent
            // now (it stays as it is).
            var roofed = new string[1];
            if (WetSky(pit) != null)
                foreach (object s in RoofPit(pit, roofed)) yield return s;
            string wet = WetSky(pit);
            if (wet != null)
                throw new TaskFail("the kiln at " + P(pit) + " waits unlit: " + wet + (roofed[0] != null ? " (no block over it: " + roofed[0] + ")" : "") + "; lit now it would go out at once — it is lit when the sky clears (a roof two blocks above it keeps rain and snow off)");
            var stages = KilnStages.GetValue(kiln) as BuildStage[];
            if (stages == null) throw new TaskFail("the kiln has no build stages");
            // What it all takes, by kind (one kind of fuel throughout, as the game wants).
            string fuelWanted = (string)o["fuel"];
            ItemStack fuelKind = null;
            int fuelStages = 0;
            var need = new Dictionary<string, int>();
            int done = (int)KilnStage.GetValue(kiln);                  // stages already built count for nothing
            for (int si = done; si < stages.Length; si++)
            {
                BuildStage st = stages[si];
                if (st.Materials == null || st.Materials.Length == 0) continue;
                if (st.Materials.Length == 1)
                {
                    string c = st.Materials[0].ItemStack.Collectible.Code.ToShortString();
                    int n0;
                    need.TryGetValue(c, out n0);
                    need[c] = n0 + st.Materials[0].ItemStack.StackSize;
                }
                else fuelStages++;
            }
            if (fuelStages > 0)
            {
                // The fuel stages offer a choice: the asked kind, else the one there is most of.
                BuildStage fs = null;
                foreach (BuildStage st in stages) if (st.Materials != null && st.Materials.Length > 1) { fs = st; break; }
                int bestHave = -1;
                foreach (BuildStageMaterial m in fs.Materials)
                {
                    // Fuel already in the kiln decides the kind: the game takes one kind of fuel per kiln.
                    for (int j = 4; j < kiln.Inventory.Count; j++)
                    {
                        if (!kiln.Inventory[j].Empty && kiln.Inventory[j].Itemstack.Collectible == m.ItemStack.Collectible) fuelWanted = m.ItemStack.Collectible.Code.Path;
                    }
                }
                // Of the kinds carried in full, the cheapest (12.11: «лучше накопать торфа»): peat, firewood,
                // coal from the ground, charcoal and coke last (the smith's); none in full — the one there is most of.
                int bestRank = int.MaxValue;
                foreach (BuildStageMaterial m in fs.Materials)
                {
                    ItemStack ms = m.ItemStack;
                    if (fuelWanted != null && !ms.Collectible.Code.Path.Contains(fuelWanted)) continue;
                    CollectibleObject co = ms.Collectible;
                    int have = CountCarried(st2 => st2 != null && st2.Collectible == co);
                    int rank = KilnFuelRank(co.Code.Path);
                    bool full = have >= fuelStages * ms.StackSize, bestFull = fuelKind != null && bestHave >= fuelStages * fuelKind.StackSize;
                    if (fuelKind == null || (full && !bestFull)
                        || (full == bestFull && (full ? rank < bestRank : have > bestHave || (have == bestHave && rank < bestRank))))
                    {
                        bestHave = have;
                        bestRank = rank;
                        fuelKind = ms;
                    }
                }
                if (fuelKind == null) throw new TaskFail("this kiln burns none of: " + fuelWanted);
            }
            foreach (KeyValuePair<string, int> kv in need)
            {
                string code = kv.Key;
                System.Func<ItemStack, bool> m = st => st != null && st.Collectible.Code.ToShortString() == code;
                if (CountCarried(m) < kv.Value)
                {
                    var some = new int[1];
                    foreach (object s in GatherSome(m, kv.Value - CountCarried(m), some)) yield return s;
                }
            }
            if (fuelKind != null)
            {
                CollectibleObject fco = fuelKind.Collectible;
                System.Func<ItemStack, bool> fm = st => st != null && st.Collectible == fco;
                int fneed = fuelStages * fuelKind.StackSize;
                if (CountCarried(fm) < fneed)
                {
                    var some = new int[1];
                    foreach (object s in GatherSome(fm, fneed - CountCarried(fm), some)) yield return s;
                }
            }
            var missing = new List<string>();
            foreach (KeyValuePair<string, int> kv in need)
            {
                string code = kv.Key;
                int have = CountCarried(st => st != null && st.Collectible.Code.ToShortString() == code);
                if (have < kv.Value) missing.Add(code + " " + have + "/" + kv.Value);
            }
            if (fuelKind != null)
            {
                CollectibleObject fco = fuelKind.Collectible;
                int have = CountCarried(st => st != null && st.Collectible == fco);
                if (have < fuelStages * fuelKind.StackSize) missing.Add(fco.Code.ToShortString() + " " + have + "/" + (fuelStages * fuelKind.StackSize));
            }
            if (missing.Count > 0) throw new TaskFail("the pieces lie in the pit at " + P(pit) + ", but for the kiln I lack " + string.Join(", ", missing.ToArray()));
            foreach (object s in ReachFor(pit)) yield return s;
            FaceTowards(new Vec3d(pit.X + 0.5, pit.Y + 0.3, pit.Z + 0.5));
            for (int guard = 0; guard < 32 && !kiln.IsComplete; guard++)
            {
                BuildStage st = kiln.NextBuildStage;
                ItemStack mat = null;
                foreach (BuildStageMaterial m in st.Materials)
                {
                    if (st.Materials.Length > 1 && fuelKind != null && m.ItemStack.Collectible != fuelKind.Collectible) continue;
                    mat = m.ItemStack;
                    break;
                }
                if (mat == null) throw new TaskFail("no material for the kiln's next stage");
                CollectibleObject mco = mat.Collectible;
                if (!Equip(st2 => st2 != null && st2.Collectible == mco && st2.StackSize > 0)) throw new TaskFail("I ran out of " + mco.Code.ToShortString());
                PlayAnim("interactstatic");
                yield return 0.4;
                StopAnim("interactstatic");
                int left = mat.StackSize;
                for (int j = 4; j < kiln.Inventory.Count && left > 0; j++)
                {
                    ItemSlot hand = bot.RightHandItemSlot;
                    if (hand.Empty || hand.Itemstack.Collectible != mco)
                    {
                        if (!Equip(st2 => st2 != null && st2.Collectible == mco)) break;
                        hand = bot.RightHandItemSlot;
                    }
                    left -= hand.TryPutInto(sapi.World, kiln.Inventory[j], left);
                    hand.MarkDirty();
                }
                if (left > 0) throw new TaskFail("could not put all the " + mco.Code.ToShortString() + " in (" + left + " short)");
                KilnStage.SetValue(kiln, (int)KilnStage.GetValue(kiln) + 1);
                kiln.DetermineBuildStages();
                kiln.DetermineStorageProperties(null);
                kiln.MarkDirty(true);
                JsonObject attrs = mco.Attributes;
                if (attrs != null && attrs["placeSound"].Exists)
                    sapi.World.PlaySoundAt(AssetLocation.Create(attrs["placeSound"].AsString(), mco.Code.Domain).WithPathPrefixOnce("sounds/"), pit, -0.4, null);
                SyncGear();
                SaveBag();
            }
            // A pit the game would not light (a side open, a side that burns): mended when earth can, else said now, not after
            // sixteen tries with the torch (14.11 Забава: «built but would not light», the west side of the pit was air).
            var sound = new string[1];
            foreach (object s in SealPit(pit, sound)) yield return s;
            if (sound[0] != null)
                throw new TaskFail("the kiln at " + P(pit) + " cannot be lit: " + sound[0] + "; its pieces and fuel stay in it — mend that, then kiln at=" + pit.X + "," + pit.Y + "," + pit.Z);
            // And light it, as one lights a firepit.
            bool lit = false;
            int catches = 0;
            foreach (object s in Ignite(pit, () =>
            {
                if (!kiln.CanIgnite) return false;
                kiln.TryIgnite(null);
                return kiln.Lit;
            }, ok => lit = ok, n => catches = n)) yield return s;
            if (!lit && catches == 0)
                throw new TaskFail("the kiln at " + P(pit) + " is built, but my firestarter did not catch in " + IgniteDrills + " drills; its pieces and fuel stay in it — kiln at=" + pit.X + "," + pit.Y + "," + pit.Z + " again, or light it with a lit torch");
            if (!lit) throw new TaskFail("the kiln at " + P(pit) + " is built but would not light (the light tried " + catches + " times): " + WhyNotLit(kiln, pit));
            // Back from it first: its fire (the cell above it) burns whoever comes within an eighth of a block, and the
            // bot stood by it while it took (Добрыня burned at his kiln, 10.10; Costs.cs).
            foreach (object s in StepBackFromFire(pit)) yield return s;
            yield return 6.0;                                            // the fire's own checks run every few seconds
            kiln = ba.GetBlockEntity(pit) as BlockEntityPitKiln;
            if (kiln == null || !kiln.Lit)
                throw new TaskFail("the kiln at " + P(pit) + " went out right away" + (WetSky(pit) != null ? ": rain or snow falls on it (a roof two blocks up keeps it off)" : "") + "; kiln lights it again");
            double hours = kiln.BurningUntilTotalHours - sapi.World.Calendar.TotalHours;
            RecordWork("kiln", pit, KilnContents(kiln), hours);          // told when it has fired (Ready.cs)
            job.Status = (pitSwapNote != null ? pitSwapNote + "; " : "") + "the kiln at " + P(pit) + " burns for " + N(hours) + " game hours (about " + N(RealMinutes(hours)) + " min); firing: " + KilnContents(kiln) + "; then kiln take=true; " + CarriedText();
        }

        /// <summary>Rain or snow falling on that cell now (open to the sky).</summary>
        bool Raining(BlockPos p)
        {
            if (sapi.World.BlockAccessor.GetRainMapHeightAt(p.X, p.Z) > p.Y) return false;
            var ws = sapi.ModLoader.GetModSystem<WeatherSystemBase>();
            return ws != null && ws.GetPrecipitation(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5)) > 0.05;
        }

        /// <summary>Real minutes for so many game hours at the world's present speed of time.</summary>
        double RealMinutes(double gameHours)
        {
            float speed = sapi.World.Calendar.SpeedOfTime * sapi.World.Calendar.CalendarSpeedMul;
            return speed <= 0 ? 0 : gameHours * 3600.0 / speed / 60.0;
        }

        /// <summary>
        /// Lights something with a lit torch (held in the left hand or from the bag: always, after 3 s) or a firestarter
        /// (one try in four catches, and only then it wears). light() does the lighting and says if it took.
        /// </summary>
        IEnumerable<object> Ignite(BlockPos pos, System.Func<bool> light, System.Action<bool> done, System.Action<int> caught = null)
        {
            ItemSlot igniter = null;
            bool torch = false;
            if (!bot.LeftHandItemSlot.Empty && IsLitTorch(bot.LeftHandItemSlot.Itemstack)) { igniter = bot.LeftHandItemSlot; torch = true; }
            else if (Equip(IsLitTorch)) { igniter = bot.RightHandItemSlot; torch = true; }
            else
            {
                IEnumerator<object> f = FetchTo("firestarter", false, 16).GetEnumerator();
                string fail = null;
                while (true)
                {
                    try
                    {
                        if (!f.MoveNext()) break;
                    }
                    catch (TaskFail e)
                    {
                        fail = e.Message;
                        break;
                    }
                    yield return f.Current;
                }
                if (fail != null) throw new TaskFail("nothing to light it with: a lit torch or a firestarter (" + fail + ")");
                igniter = bot.RightHandItemSlot;
            }
            foreach (object s in ReachFor(pos)) yield return s;
            bool ok = false;
            // A firestarter is drilled on till it catches, as a player drills it (16.11 «Проба» Забава: 16 drills, none caught
            // — one lighting in a hundred — and «built but would not light: the game gave no reason»; the elder's goal ended
            // failed). Up to IgniteDrills drills, at most 16 catches (each catch wears it and tries the light).
            int catches = 0;
            int tries = torch ? 16 : IgniteDrills;
            for (int attempt = 0; attempt < tries && !ok && catches < 16; attempt++)
            {
                FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.3, pos.Z + 0.5));
                PlayAnim("startfire", 4f);
                if (!torch) sapi.World.PlaySoundAt(HandDrillSound, bot, null, false, 16, 1f);
                yield return 3.2;
                StopAnim("startfire");
                if (igniter.Empty) throw new TaskFail("my firestarter is used up");
                if (!torch)
                {
                    if (sapi.World.Rand.NextDouble() > 0.25) continue;
                    igniter.Itemstack.Collectible.DamageItem(sapi.World, bot, igniter);
                    igniter.MarkDirty();
                    SyncGear();
                }
                if (torch) sapi.World.PlaySoundAt(TorchIgniteSound, pos, 0, null);
                catches++;
                ok = light();
            }
            caught?.Invoke(catches);
            done(ok);
        }

        const int IgniteDrills = 64;    // a firestarter's drills before giving up (one in four catches: 0.75^64 — never by luck)

        /// <summary>Takes what a finished pit kiln fired (it is left lying in the pit) into the bag; at=[x,y,z] or the nearest within 8 m.</summary>
        IEnumerable<object> KilnTake(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // at= as [x,y,z] or "x,y,z" / "x y z" (27.10 Железный Брод: Милава's at= was not an array — the nearest pit was
            // taken, the one with a raw axe mold, not hers with the fired prospecting pick's).
            BlockPos pit = o["at"] != null ? SpotArg(o["at"]) : null;
            if (o["at"] != null && pit == null) throw new TaskFail("at=x,y,z of the pit, e.g. at=" + bot.ServerPos.AsBlockPos.X + "," + bot.ServerPos.AsBlockPos.Y + "," + bot.ServerPos.AsBlockPos.Z);
            if (pit == null)
            {
                // The nearest pit with fired pieces (of what= when named) before one with raw pieces only or a burning kiln.
                System.Func<ItemStack, bool> named = o["what"] == null ? (st => true) : Matcher((string)o["what"]);
                BlockPos first = null;
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 8, 4, b => b is BlockGroundStorage, 64))
                {
                    var g = ba.GetBlockEntity(p) as BlockEntityGroundStorage;
                    if (g == null || g.Inventory.Empty) continue;
                    var k = g as BlockEntityPitKiln;
                    if (k == null && PitProblem(p) != null) continue;          // things on the floor, not in a pit
                    if (first == null) first = p;
                    if (k != null) continue;
                    bool fired = false;
                    foreach (ItemSlot sl in g.Inventory)
                        if (!sl.Empty && !Fireable(sl.Itemstack) && !(CodeOf(sl.Itemstack) ?? "").Contains("-raw") && named(sl.Itemstack))
                            fired = true;       // (a raw tool mold is not Fireable here: the stand 27.10 took it)
                    if (!fired) continue;
                    pit = p;
                    break;
                }
                if (pit == null) pit = first;
            }
            if (pit == null) throw new TaskFail("no pit kiln within 8 m");
            var kiln = ba.GetBlockEntity(pit) as BlockEntityPitKiln;
            if (kiln != null)
            {
                if (kiln.Lit)
                {
                    double hours = kiln.BurningUntilTotalHours - sapi.World.Calendar.TotalHours;
                    throw new TaskFail("the kiln at " + P(pit) + " still burns: " + N(Math.Max(0, hours)) + " game hours more (about " + N(RealMinutes(Math.Max(0, hours))) + " min)");
                }
                throw new TaskFail("the kiln at " + P(pit) + " is not lit (kiln at=[" + pit.X + "," + pit.Y + "," + pit.Z + "] finishes it)");
            }
            var gs = ba.GetBlockEntity(pit) as BlockEntityGroundStorage;
            if (gs == null || gs.Inventory.Empty) throw new TaskFail("nothing lies at " + P(pit));
            foreach (object s in ReachFor(pit)) yield return s;
            FaceTowards(new Vec3d(pit.X + 0.5, pit.Y + 0.2, pit.Z + 0.5));
            var took = new List<string>();
            var left = new List<string>();
            for (int i = 0; i < gs.Inventory.Count; i++)
            {
                if (gs.Inventory[i].Empty) continue;
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                ItemStack st = gs.Inventory[i].TakeOutWhole();
                int had = st.StackSize;
                ItemStack rest = PutInBag(st);
                // What the bag has no room for stays in the pit, not thrown at its edge (18.10 e278 Вышата, bag 15 of 16:
                // «took crock x1 ×4», one crock in the bag, three lost — a crock is one to a place).
                if (rest != null && rest.StackSize > 0)
                {
                    gs.Inventory[i].Itemstack = rest;
                    gs.Inventory[i].MarkDirty();
                    left.Add(CodeOf(rest) + " x" + rest.StackSize);
                }
                if (rest == null || rest.StackSize < had) took.Add(CodeOf(st) + " x" + (had - (rest == null ? 0 : rest.StackSize)));
                WallSound(gs);
            }
            if (left.Count == 0) ba.SetBlock(0, pit);
            else gs.MarkDirty(true);
            if (took.Count == 0)
                throw new TaskFail("my bag is full: the fired pieces stay in the pit at " + P(pit) + " (" + string.Join(", ", left.ToArray())
                    + ") — make room in the bag and take them then; " + CarriedText());
            string filled = "";
            if (left.Count == 0 && KilnInTheWay(pit) != null)
            {
                // An empty pit on the way to a store, a door, a fire: filled again, not left open to fall into (07.11
                // «Железный Брод» №53: Забава down the old kiln pit by the cellar's door, no way out; the pits of before
                // №40 lie there). A block of earth (cobblestone, rock) of the bag; none — it stays open, said so.
                int slot = BagFind(st => st != null && st.Class == EnumItemClass.Block && RoofingCode(st.Collectible.Code.Path));
                if (slot >= 0)
                {
                    var fillCells = new JArray();
                    fillCells.Add(new JArray(pit.X, pit.Y, pit.Z, bag[slot].Itemstack.Collectible.Code.Path));
                    string before = job.Status;
                    IEnumerator<object> go = PlaceSkill(new JObject { ["cells"] = fillCells }).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!go.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            break;
                        }
                        yield return go.Current;
                    }
                    job.Status = before;
                    filled = ba.GetBlock(pit, BlockLayersAccess.Solid).Replaceable < 6000 ? "; the empty pit filled (by " + KilnInTheWay(pit) + ")" : "";
                }
                if (filled.Length == 0) filled = "; the empty pit stays open by " + KilnInTheWay(pit) + " — fill it with a block of earth";
            }
            job.Status = "took " + string.Join(", ", took.ToArray()) + " out of the pit at " + P(pit)
                + (left.Count > 0 ? "; left in the pit, no room in my bag: " + string.Join(", ", left.ToArray()) : "") + filled + "; " + CarriedText();
        }
    }
}
