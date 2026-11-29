using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Smithing like a player at a forge and an anvil: fuel the forge, light it, heat the bloom (pumping the
    /// bellows if there are any), carry it with tongs to the anvil, hammer it, take it back to the forge when it
    /// gets too cold, and pick up the ingot. Each hammer blow is the anvil's own helve hammer step
    /// (BlockEntityAnvil.OnHelveHammerHit, one voxel per blow), timed like a player's swing.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly AssetLocation AnvilHitSound = new AssetLocation("game:sounds/effect/anvilhit");
        static readonly AssetLocation IngotSound = new AssetLocation("game:sounds/block/ingot");
        static readonly AssetLocation CharcoalSound = new AssetLocation("game:sounds/block/charcoal");
        static readonly AssetLocation BellowsSound = new AssetLocation("game:sounds/effect/bellows");

        static bool IsForgeFuel(ItemStack st)
        {
            CombustibleProperties cp = st == null ? null : st.Collectible.CombustibleProps;
            return cp != null && cp.BurnTemperature > 1000;
        }

        static bool IsIgniter(ItemStack st)
        {
            if (st == null) return false;
            string p = st.Collectible.Code.Path;
            return p.StartsWith("firestarter") || (p.StartsWith("torch-") && p.Contains("-lit"));
        }

        int FuelInBag(System.Func<ItemStack, bool> fuel)
        {
            int n = 0;
            foreach (ItemSlot s in bag) if (!s.Empty && fuel(s.Itemstack)) n += s.StackSize;
            return n;
        }

        T BlockEntityAt<T>(BlockPos pos) where T : BlockEntity => pos == null ? null : sapi.World.BlockAccessor.GetBlockEntity(pos) as T;

        readonly Dictionary<string, System.Type> entityTypes = new Dictionary<string, System.Type>();

        /// <summary>A block whose block entity is a T, by the class the block names (EntityClass → the registered type). A
        /// search among any block entities kept only the nearest few hundred, and a base of chiseled blocks, crates and
        /// farmland has more than that within 30 m (23.10 e469: Михаил's iron anvil 24 m from the helve was the 638th of
        /// 1310, so the helve worked alone).</summary>
        bool EntityIs<T>(Block b) where T : BlockEntity
        {
            if (b == null || b.EntityClass == null) return false;
            System.Type t;
            if (!entityTypes.TryGetValue(b.EntityClass, out t)) entityTypes[b.EntityClass] = t = sapi.ClassRegistry.GetBlockEntity(b.EntityClass);
            return t != null && typeof(T).IsAssignableFrom(t);
        }

        /// <summary>A block entity of type T given as key=[x,y,z] in the order, else the nearest one.</summary>
        BlockPos StationArg<T>(JObject o, string key, string name) where T : BlockEntity
        {
            if (o[key] is JArray a && a.Count >= 3)
            {
                var p = new BlockPos((int)a[0], (int)a[1], (int)a[2], 0);
                if (BlockEntityAt<T>(p) == null) throw new TaskFail("no " + name + " at " + P(p));
                return p;
            }
            foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 16, 6, EntityIs<T>, 8))
            {
                if (BlockEntityAt<T>(p) != null) return p;
            }
            throw new TaskFail("no " + name + " within 16 m");
        }

        static bool SmithRecipeMatches(SmithingRecipe recipe, string wanted)
        {
            if (string.IsNullOrWhiteSpace(wanted)) return true;
            if (recipe == null) return false;
            string want = wanted.ToLowerInvariant().Replace(" ", "");
            string name = recipe.Name == null ? "" : recipe.Name.Path.ToLowerInvariant().Replace(" ", "");
            string output = recipe.Output == null || recipe.Output.ResolvedItemstack == null ? "" :
                recipe.Output.ResolvedItemstack.Collectible.Code.Path.ToLowerInvariant();
            if (name.Contains(want)) return true;
            // A code with its metal (axehead-iron) is a whole word of the output: «axehead-iron» is a part of
            // «pickaxehead-iron» (17.10 e193: the errand could not forge axe heads for fear of making pickaxe heads).
            int at = output.IndexOf(want, StringComparison.Ordinal);
            if (at < 0) return false;
            return want.IndexOf('-') < 0 || at == 0 || !char.IsLetter(output[at - 1]);
        }

        /// <summary>The wanted word is the recipe's whole name or the first word of what it makes (axehead → axehead-iron).</summary>
        static bool SmithRecipeWhole(SmithingRecipe recipe, string wanted)
        {
            if (recipe == null || string.IsNullOrWhiteSpace(wanted)) return false;
            string want = wanted.ToLowerInvariant().Replace(" ", "");
            string name = recipe.Name == null ? "" : recipe.Name.Path.ToLowerInvariant().Replace(" ", "");
            string output = recipe.Output == null || recipe.Output.ResolvedItemstack == null ? "" :
                recipe.Output.ResolvedItemstack.Collectible.Code.Path.ToLowerInvariant();
            return name == want || output == want || output.StartsWith(want + "-") || output.Split('-')[0] == want;
        }

        bool SmithMaterialMatches(ItemStack stack, System.Func<ItemStack, bool> named)
        {
            if (stack == null) return false;
            if (named(stack)) return true;
            if (!(stack.Collectible is ItemWorkItem)) return false;
            // The game's ItemWorkItem.GetBaseMaterial uses this metal and domain.
            // A copper order must not take an unrelated iron workpiece.
            string metal = stack.Collectible.Variant["metal"];
            string domain = stack.Collectible.Attributes == null ? "game" :
                stack.Collectible.Attributes["baseMaterialDomain"].AsString("game");
            Item material = sapi.World.GetItem(AssetLocation.Create("ingot-" + metal, domain));
            return material != null && named(new ItemStack(material));
        }

        bool CarriedSmithRecipeMatches(ItemStack stack, string wanted, Dictionary<int, bool> cache)
        {
            if (stack == null || string.IsNullOrWhiteSpace(wanted)) return true;
            int selected = stack.Attributes.GetInt("selectedRecipeId", -1);
            if (selected < 0) return true;
            bool matches;
            if (cache.TryGetValue(selected, out matches)) return matches;
            IAnvilWorkable workable = stack.Collectible.GetCollectibleInterface<IAnvilWorkable>();
            var recipes = workable == null ? null : MatchingRecipes.Invoke(workable, new object[] { stack }) as System.Collections.IList;
            if (recipes != null)
                foreach (object entry in recipes)
                    if (((SmithingRecipe)entry).RecipeId == selected)
                        matches = SmithRecipeMatches((SmithingRecipe)entry, wanted);
            cache[selected] = matches;
            return matches;
        }

        /// <summary>
        /// smith n=: n pieces one after another at the same anvil and forge, each the whole way a player goes (SmithSkill:
        /// heat with the bellows, tongs, onto the anvil, the hammer, a reheat when it cools, the ingot picked up). Made for
        /// the blooms forged by hand without a helve hammer (17.11 «Проба»: «Отправь кого-то из неписей ковать
        /// крицу в поселковой кузнице… нужны слитки металла» — the residents said «не умею»: the help sent blooms to the
        /// helve only). Ends early, with what was made, when no more of the piece is carried or in the stores by the anvil.
        /// </summary>
        IEnumerable<object> SmithMany(JObject o)
        {
            int n = (int?)o["n"] ?? 1;
            if (n <= 1)
            {
                foreach (object s in SmithSkill(o)) yield return s;
                yield break;
            }
            if (n > 64) throw new TaskFail("smith n must be 1..64");
            string what = (string)o["what"] ?? "ironbloom";
            Dictionary<string, int> had = Carried();
            int done = 0;
            string last = null;
            var leftNotes = new List<string>();      // what of each piece stayed on the ground by the anvil, and where
            // ingots= (how many one piece takes): the forge is loaded with the ingots of as many pieces as it holds (4 in all),
            // heated once, and the pieces are made from it one after another; the stack is topped up when it is used up.
            // Not said: from the recipe, as a smith knows what a piece takes (an arrowhead batch is one ingot: 4 heat at once).
            if (o["ingots"] == null)
            {
                int known = SmithIngotsPerPiece(what, (string)o["recipe"]);
                if (known > 0) o["ingots"] = known;
            }
            int perPiece = Math.Max(1, (int?)o["ingots"] ?? 1);
            bool batching = o["ingots"] != null && perPiece <= ForgeStackMax;
            BlockPos forgeAt = null;
            System.Func<ItemStack, bool> ingotNamed = st => st != null && st.Collectible is ItemIngot && Matcher(what)(st);
            if (batching)
            {
                BlockPos anvilAt = StationArg<BlockEntityAnvil>(o, "anvil", "anvil");
                forgeAt = StationArg<BlockEntityForge>(o, "forge", "forge");
                o["anvil"] = new JArray(anvilAt.X, anvilAt.Y, anvilAt.Z);        // found once for all the pieces
                o["forge"] = new JArray(forgeAt.X, forgeAt.Y, forgeAt.Z);
            }
            for (int i = 0; i < n; i++)
            {
                o["_resumeN"] = n - done;               // what is left if another order breaks in (Jobs.Resumption)
                var one = (JObject)o.DeepClone();
                one.Remove("n");
                if (batching)
                {
                    one["_keepForge"] = true;
                    // What lies in the forge from the last piece is used as it is; a new batch is loaded once it is empty.
                    int inForge = ForgeIngots(BlockEntityAt<BlockEntityForge>(forgeAt), ingotNamed);
                    one["load"] = inForge > 0 ? 0 : Math.Min(ForgeStackMax / perPiece, n - done) * perPiece;
                }
                IEnumerator<object> it = SmithSkill(one).GetEnumerator();
                string fail = null;
                try
                {
                    while (true)
                    {
                        try { if (!it.MoveNext()) break; }
                        catch (TaskFail f) { fail = f.Message; break; }
                        yield return it.Current;
                    }
                }
                finally { it.Dispose(); }
                if (one["_leftNote"] != null) leftNotes.Add((string)one["_leftNote"]);
                if (fail != null)
                {
                    if (done == 0) throw new TaskFail(fail + (leftNotes.Count > 0 ? "; " + string.Join("; ", leftNotes.ToArray()) : ""));
                    // None left to begin: the batch is done with what there was. Anything else: said with what was made.
                    if (fail.StartsWith("need " + what.TrimStart('=')) || fail.StartsWith("need =" + what.TrimStart('=')))
                    {
                        last = "no more " + what + " carried or in the stores by the anvil";
                        break;
                    }
                    throw new TaskFail("forged " + done + " of " + n + " (" + what + "), got " + Gained(had) + " in my bag"
                        + (leftNotes.Count > 0 ? "; " + string.Join("; ", leftNotes.ToArray()) : "") + "; then: " + fail);
                }
                done++;
                Progress("forged " + done + " of " + n + " (" + what + ")");
            }
            if (batching)
                foreach (object s in ForgeBatchToBag(forgeAt, ingotNamed)) yield return s;       // none of the batch left lying in the forge
            job.Status = "forged " + done + " of " + n + " " + what + " by hand at the anvil; got " + Gained(had) + " in my bag"
                + (leftNotes.Count > 0 ? "; " + string.Join("; ", leftNotes.ToArray()) : "")
                + (last != null ? " (" + last + ")" : "") + "; " + CarriedText();
        }

        IEnumerable<object> SmithSkill(JObject o)
        {
            string what = (string)o["what"] ?? "ironbloom";
            string recipeWant = (string)o["recipe"];        // which thing to make (4setsofnails, plate...) when several fit
            System.Func<ItemStack, bool> named = Matcher(what);
            // On the anvil an ingot becomes a work item (workitem-copper): the same piece in the hand and the forge after.
            var recipeCache = new Dictionary<int, bool>();
            System.Func<ItemStack, bool> isPiece = st => SmithMaterialMatches(st, named) && CarriedSmithRecipeMatches(st, recipeWant, recipeCache);
            Action<BlockEntityAnvil> checkAnvil = a =>
            {
                if (a == null) throw new TaskFail("the anvil is gone");
                if (a.WorkItemStack == null) return;
                if (!SmithMaterialMatches(a.WorkItemStack, named) || !SmithRecipeMatches(a.SelectedRecipe, recipeWant))
                    throw new TaskFail("the anvil holds another workpiece: " + CodeOf(a.WorkItemStack) + ", recipe " +
                        (a.SelectedRecipe == null || a.SelectedRecipe.Name == null ? "not selected" : a.SelectedRecipe.Name.Path) +
                        "; requested " + what + (recipeWant == null ? "" : " / " + recipeWant));
            };
            // ingots=: how many ingots one piece takes (the first on the anvil, the rest added as it needs metal). They go into the
            // forge together, up to what it holds (4), heat once, and are taken out one at a time as the work calls for them.
            // load=: how many to put in (SmithMany: for the pieces it still has to make); 0: what lies in the forge is used.
            // Without ingots= one ingot is heated at a time, as before (blooms, single plates).
            int perPiece = Math.Max(1, (int?)o["ingots"] ?? 1);
            bool batching = o["ingots"] != null && perPiece <= ForgeStackMax;
            int load = !batching ? 1 : Math.Max(1, Math.Min(ForgeStackMax, o["load"] != null ? (int)o["load"] : perPiece));
            bool keepForge = (bool?)o["_keepForge"] ?? false;      // SmithMany: the rest of the batch is for its next piece
            System.Func<ItemStack, bool> ingotNamed = st => st != null && st.Collectible is ItemIngot && named(st);
            BlockPos anvilPos = StationArg<BlockEntityAnvil>(o, "anvil", "anvil");
            BlockPos forgePos = StationArg<BlockEntityForge>(o, "forge", "forge");
            var anvil = BlockEntityAt<BlockEntityAnvil>(anvilPos);
            Vec3d top = new Vec3d(anvilPos.X + 0.5, anvilPos.Y + 0.7, anvilPos.Z + 0.5);
            HashSet<long> lyingBefore = LyingAround(top, 4);       // what falls at the anvil later is the work's
            Dictionary<string, int> had = Carried();
            int hits = 0, heats = 0, added = 0;
            string setAside = null;
            if (anvil != null && anvil.WorkItemStack != null
                && (!SmithMaterialMatches(anvil.WorkItemStack, named) || !SmithRecipeMatches(anvil.SelectedRecipe, recipeWant))
                && ((bool?)o["clear"] ?? true))
            {
                // Another piece left on the anvil is taken off as a player takes it (13.10 e61: a tin bronze plate Михаил's
                // agent began and left, and the iron pickaxe head the routine wanted was refused every half hour): the game
                // keeps its shape in the piece (ditchWorkItemStack) and drops it by the anvil; picked up with the work's
                // things, to be finished another time.
                setAside = CodeOf(anvil.WorkItemStack);
                anvil.ditchWorkItemStack(null);
                Progress("took the " + setAside + " off the anvil to make room (it keeps its shape; into my bag)");
            }
            ItemStack onAnvil = anvil.WorkItemStack;
            checkAnvil(anvil);
            var forge0 = BlockEntityAt<BlockEntityForge>(forgePos);
            if (!forge0.WorkItemSlot.Empty && !isPiece(forge0.WorkItemSlot.Itemstack))
                throw new TaskFail("the forge holds another workpiece: " + CodeOf(forge0.WorkItemSlot) + "; requested " + what + " / " + recipeWant);

            // Tongs in the left hand, as a player needs them for hot metal.
            foreach (object s in FetchTo("tongs", true, 16)) yield return s;
            // The piece: on the anvil already, in the forge, or in the bag (else fetched from around).
            bool inForge = !forge0.WorkItemSlot.Empty && isPiece(forge0.WorkItemSlot.Itemstack);
            bool resumeOnly = (bool?)o["resumeOnly"] ?? false;
            var matchingPiece = isPiece;
            System.Func<ItemStack, bool> unfinished = st => st != null && st.Collectible is ItemWorkItem && matchingPiece(st);
            bool carriedPiece = BagFind(unfinished) >= 0 ||
                (!bot.RightHandItemSlot.Empty && unfinished(bot.RightHandItemSlot.Itemstack));
            if (resumeOnly && onAnvil == null && !inForge && !carriedPiece)
                throw new TaskFail("resume piece missing: inspect the original anvil, forge and bag; no new ingot used");
            // Prefer a matching shaped piece over unused ingots in an earlier bag slot.
            if (carriedPiece && onAnvil == null && !inForge) isPiece = unfinished;
            Progress("smith " + (resumeOnly ? "resume" : "work") + ": " + what + " / " + recipeWant +
                "; anvil " + P(anvilPos) + "; forge " + P(forgePos));
            if (onAnvil == null && !inForge && BagFind(isPiece) < 0 && (bot.RightHandItemSlot.Empty || !isPiece(bot.RightHandItemSlot.Itemstack)))
            {
                foreach (object s in FetchTo(what, false, 16)) yield return s;
                Unequip();
            }
            // A batch heats together: the rest of its ingots from the store by the anvil too, not only the first (24.11 e290).
            if (batching && load > 1 && onAnvil == null && !inForge)
            {
                int have = BagCount(ingotNamed);
                BlockPos chest = have < load ? NearestContainerWith(bot.ServerPos.XYZ, 16, ingotNamed) : null;
                if (chest != null)
                {
                    Progress("taking " + (load - have) + " more " + what.TrimStart('=') + " for one heat from the container at " + P(chest));
                    foreach (object s in TakeFrom(chest, ingotNamed, load - have, false)) yield return s;
                }
            }
            for (int round = 0; round < 12; round++)
            {
                anvil = BlockEntityAt<BlockEntityAnvil>(anvilPos);
                checkAnvil(anvil);
                // A restart may leave the additional ingot heating while the
                // original shape has cooled on the anvil. Finish that transfer
                // before trying to put the original shape into the same forge.
                var pendingForge = BlockEntityAt<BlockEntityForge>(forgePos);
                if (anvil.WorkItemStack != null && MetalDeficit(anvil) > 0 && pendingForge != null &&
                    !pendingForge.WorkItemSlot.Empty && pendingForge.WorkItemSlot.Itemstack.Collectible is ItemIngot)
                {
                    foreach (object s in AddSmithMetal(anvilPos, forgePos, checkAnvil, () => added++)) yield return s;
                    heats++;
                    if (anvil.WorkItemStack == null) break;
                }
                if (anvil.WorkItemStack == null || !anvil.CanWorkCurrent)
                {
                    bool reheat = anvil.WorkItemStack != null;
                    if (reheat)
                    {
                        Progress("the piece cooled down on the anvil, back to the forge");
                        foreach (object s in TakeOffAnvil(anvilPos, checkAnvil)) yield return s;
                        // The forge has one work slot: the batch of ingots heating in it makes way for the cooled piece.
                        foreach (object s in ForgeBatchToBag(forgePos, ingotNamed)) yield return s;
                    }
                    foreach (object s in HeatAtForge(forgePos, isPiece, 0, false, reheat ? 1 : load)) yield return s;
                    heats++;
                    foreach (object s in PlaceOnAnvil(anvilPos, recipeWant)) yield return s;
                }
                foreach (object s in Fetch("hammer")) yield return s;
                int before = hits;
                bool shortOfMetal = false;
                foreach (object s in Hammer(anvilPos, () => hits++, checkAnvil, () => shortOfMetal = true)) yield return s;
                anvil = BlockEntityAt<BlockEntityAnvil>(anvilPos);
                if (anvil != null && anvil.WorkItemStack == null) break;      // finished
                if (shortOfMetal)
                {
                    foreach (object s in AddSmithMetal(anvilPos, forgePos, checkAnvil, () => added++)) yield return s;
                    heats++;
                    if (anvil.WorkItemStack == null) break;
                    continue;
                }
                if (hits == before && anvil != null && anvil.CanWorkCurrent) throw new TaskFail("the hammer does nothing to the piece");
            }
            anvil = BlockEntityAt<BlockEntityAnvil>(anvilPos);
            if (anvil != null && anvil.WorkItemStack != null) throw new TaskFail("not finished after " + heats + " heats and " + hits + " blows");
            // The batch not used up (the piece took fewer ingots than counted): back into the bag, the forge left free.
            if (batching && !keepForge)
                foreach (object s in ForgeBatchToBag(forgePos, ingotNamed)) yield return s;
            yield return 0.8;
            // The result lands on the anvil as an item (hot): pick up what came of the work, not what lay around before.
            var swept = new string[2];
            var lyingAtStart = new HashSet<long>(lyingBefore);
            foreach (object s in SweepUp(lyingBefore, top, 4, swept)) yield return s;
            // What of the work still lies by the anvil (a full bag): said with where, not lost from the account (24.11 e292:
            // «picked up 2 arrowhead-copper», 4 more left on the ground unsaid — the resident told the player they were in a store).
            var left = new Dictionary<string, int>();
            foreach (EntityItem ei in GroundItems(top, 4, Matcher("all")))
                if (!lyingAtStart.Contains(ei.EntityId) && ei.Itemstack != null && !SweepSkips(ei.Itemstack))
                {
                    int k; left.TryGetValue(CodeOf(ei.Itemstack), out k);
                    left[CodeOf(ei.Itemstack)] = k + ei.Itemstack.StackSize;
                }
            if (left.Count > 0)
            {
                var parts = new List<string>();
                foreach (var kv in left) parts.Add(kv.Value + " " + kv.Key);
                swept[1] = "left on the ground by the anvil at " + P(anvilPos) + ": " + string.Join(", ", parts.ToArray())
                    + (swept[1] != null ? " (" + swept[1] + ")" : "");
                Progress(swept[1]);
                o["_leftNote"] = swept[1];          // SmithMany says it in its end too
            }
            // Copper, bronze, silver… off the anvil hot: dipped in water near, as a player does (26.10); an iron or
            // steel piece is not (water on it is quenching: QuenchSkill, in its range) and cools in the air (Quench.cs WaterCools).
            var forged = new HashSet<string>();
            foreach (var kv in Carried()) { int was; had.TryGetValue(kv.Key, out was); if (kv.Value > was) forged.Add(kv.Key); }
            var cooled = new string[1];
            foreach (object s in CoolInWater(st => forged.Contains(CodeOf(st)), top, cooled)) yield return s;
            job.Status = "done in " + hits + " blows and " + heats + " heats; added " + added + " ingots; got " + Gained(had) + (swept[1] != null ? " (" + swept[1] + ")" : "")
                + (setAside != null ? "; took " + setAside + " off the anvil before (it is in my bag, to finish later)" : "")
                + (cooled[0] != null ? "; " + cooled[0] : "") + "; " + CarriedText();
        }

        /// <summary>What the game's forge holds at once: BlockEntityForge.OnPlayerInteract adds another of the same ingot onto
        /// the stack in its one work slot while the stack is under 4; all of the stack are heated together to one temperature.</summary>
        const int ForgeStackMax = 4;

        /// <summary>How many plain ingots of the wanted kind lie heating in the forge (0: none, or a worked piece).</summary>
        static int ForgeIngots(BlockEntityForge forge, System.Func<ItemStack, bool> isPiece)
        {
            if (forge == null || forge.WorkItemSlot.Empty) return 0;
            ItemStack st = forge.WorkItemSlot.Itemstack;
            return st.Collectible is ItemIngot && !st.Attributes.HasAttribute("voxels") && isPiece(st) ? st.StackSize : 0;
        }

        int BagCount(System.Func<ItemStack, bool> match)
        {
            int n = 0;
            for (int i = 0; i < bag.Count; i++)
                if (!bag[i].Empty && match(bag[i].Itemstack)) n += bag[i].StackSize;
            return n;
        }

        /// <summary>The ingots left heating in the forge back into the bag (a worked piece must take the forge's one slot to be
        /// reheated, or the batch is done and no more of it is wanted); they cool there and are heated again when needed.</summary>
        IEnumerable<object> ForgeBatchToBag(BlockPos forgePos, System.Func<ItemStack, bool> isPiece)
        {
            var forge = BlockEntityAt<BlockEntityForge>(forgePos);
            if (ForgeIngots(forge, isPiece) <= 0) yield break;
            Vec3d at = new Vec3d(forgePos.X + 0.5, forgePos.Y + 0.9, forgePos.Z + 0.5);
            foreach (object s in WalkTo(at, 1.8)) yield return s;
            forge = BlockEntityAt<BlockEntityForge>(forgePos);
            if (ForgeIngots(forge, isPiece) <= 0) yield break;
            string was = forge.WorkItemSlot.StackSize + " " + CodeOf(forge.WorkItemSlot);
            ItemStack rest = PutInBag(forge.WorkItemSlot.TakeOutWhole());
            if (rest != null) { forge.WorkItemSlot.Itemstack = rest; forge.WorkItemSlot.MarkDirty(); forge.MarkDirty(true); throw new TaskFail("the forge holds " + was + " and my bag is full"); }
            forge.WorkItemSlot.MarkDirty();
            forge.MarkDirty(true);
            SaveBag();
            Progress("took the " + was + " out of the forge into my bag");
        }

        /// <summary>
        /// Fuel, fire, heat: ends with the hot piece in the right hand (tongs in the left). stack: how many of the same ingot go
        /// into the forge together on the first load (a batch: up to ForgeStackMax); the rest stay hot in the forge for the next
        /// pieces and the added metal. loadOnly: the piece is left
        /// heating in the forge (the next bloom while the helve hammer works the one on the anvil).
        /// </summary>
        IEnumerable<object> HeatAtForge(BlockPos forgePos, System.Func<ItemStack, bool> isPiece, float want = 0, bool loadOnly = false, int stack = 1)
        {
            var forge = BlockEntityAt<BlockEntityForge>(forgePos);
            if (forge == null) throw new TaskFail("the forge is gone");
            Vec3d at = new Vec3d(forgePos.X + 0.5, forgePos.Y + 0.9, forgePos.Z + 0.5);
            if (!forge.WorkItemSlot.Empty && !isPiece(forge.WorkItemSlot.Itemstack) && forge.WorkItemSlot.Itemstack.Collectible is ItemIngot
                && !forge.WorkItemSlot.Itemstack.Attributes.HasAttribute("voxels"))
            {
                // A plain ingot left heating by an interrupted forging (15.10 Михаил: «the forge holds another workpiece:
                // ingot-iron» — the extra ingot of a stopped job) is no one's half-made work: into the bag, as a smith would.
                foreach (object s in WalkTo(at, 1.8)) yield return s;
                forge = BlockEntityAt<BlockEntityForge>(forgePos);
                if (forge == null) throw new TaskFail("the forge is gone");
                if (!forge.WorkItemSlot.Empty && !isPiece(forge.WorkItemSlot.Itemstack) && forge.WorkItemSlot.Itemstack.Collectible is ItemIngot)
                {
                    string was = CodeOf(forge.WorkItemSlot);
                    ItemStack rest = PutInBag(forge.WorkItemSlot.TakeOutWhole());
                    if (rest != null) { forge.WorkItemSlot.Itemstack = rest; forge.WorkItemSlot.MarkDirty(); throw new TaskFail("the forge holds " + was + " and my bag is full"); }
                    forge.WorkItemSlot.MarkDirty();
                    forge.MarkDirty(true);
                    SaveBag();
                    Progress("took the " + was + " left in the forge into my bag first");
                }
            }
            if (!forge.WorkItemSlot.Empty && !isPiece(forge.WorkItemSlot.Itemstack))
                throw new TaskFail("the forge holds another workpiece: " + CodeOf(forge.WorkItemSlot));
            // Fuel first (charcoal, coke or coal; at most 5 pieces, of one kind: the forge's slot takes no other kind on top
            // of what lies in it — another kind goes in once that has burnt out, in the heat below).
            System.Func<ItemStack, bool> fuel = st => IsForgeFuel(st) && (forge.FuelSlot.Empty || st.Collectible == forge.FuelSlot.Itemstack.Collectible);
            if (forge.FuelLevel < 2 && FuelInBag(fuel) < 3)
            {
                // A few more than the forge takes: kept in the bag to keep the coals in while heating (14.10: «the forge
                // went out at 701 °C»). Of the kind burning in the forge if a chest has it, else any kind for later.
                BlockPos chest = NearestContainerWith(bot.ServerPos.XYZ, 16, fuel);
                System.Func<ItemStack, bool> taking = fuel;
                if (chest == null && FuelInBag(IsForgeFuel) < 3)
                {
                    chest = NearestContainerWith(bot.ServerPos.XYZ, 16, IsForgeFuel);
                    taking = IsForgeFuel;
                }
                if (chest != null) foreach (object s in TakeFrom(chest, taking, 8, false)) yield return s;
                // 14.10 e122: the forge burnt anthracite for 4.6 hours more, the bag held only bituminous coal, and every
                // smith was refused «need fuel… none in my bag» — now what burns is used and the other kind waits its turn.
                if (BagFind(fuel) < 0 && forge.FuelLevel <= 0)
                    throw new TaskFail("need fuel for the forge (charcoal, coke or coal): none in my bag or chests nearby" + NeedTag(IsForgeFuel, 8, 1));
                if (BagFind(fuel) < 0)
                    Progress("the forge burns " + CodeOf(forge.FuelSlot) + " (" + Math.Round(forge.FuelLevel, 1) + " left); "
                        + (FuelInBag(IsForgeFuel) > 0 ? "my other fuel goes in when it has burnt out" : "no more fuel in my bag"));
            }
            if (forge.FuelLevel < 2)
            {
                foreach (object s in WalkTo(at, 1.8)) yield return s;
                FaceTowards(at);
                for (int i = 0; i < 4 && forge.FuelLevel <= 4.5f; i++)
                {
                    int k = BagFind(fuel);
                    if (k < 0) break;
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                    if (bag[k].TryPutInto(sapi.World, forge.FuelSlot, 1) <= 0) break;
                    SaveBag();
                    sapi.World.PlaySoundAt(CharcoalSound, at.X, at.Y, at.Z, null, true, 16, 1f);
                    forge.MarkDirty(true);
                }
                if (forge.FuelLevel <= 0) throw new TaskFail("could not put fuel into the forge");
            }
            foreach (object s in WalkTo(at, 1.8)) yield return s;
            FaceTowards(at);
            if (!forge.IsBurning)
            {
                // Lit with a fire starter or a burning torch, held at the coals for a while. Not any torch (13.10 Михаил took
                // an extinct one from a chest — «torch» matched it — and stood with it for 11 hours: «need a fire starter or
                // a lit torch» on every try, the fire starter lying in another chest).
                if (!Equip(IsIgniter))
                    foreach (object s in Fetch("firestarter|torch-basic-lit")) yield return s;
                if (!IsIgniter(bot.RightHandItemSlot.Itemstack)) throw new TaskFail("need a fire starter or a lit torch to light the forge");
                PlayAnim("interactstatic");
                for (int i = 0; i < 12; i++)
                {
                    sapi.World.SpawnCubeParticles(forgePos, at, 0.2f, 2, 0.4f);
                    yield return 0.2;
                }
                StopAnim("interactstatic");
                if (forge.CanIgnite) forge.TryIgnite();
                ItemSlot fs = bot.RightHandItemSlot;
                if (!fs.Empty && fs.Itemstack.Collectible.Code.Path.StartsWith("firestarter"))
                {
                    fs.Itemstack.Collectible.DamageItem(sapi.World, bot, fs);
                    fs.MarkDirty();
                    SyncGear();
                }
                forge.MarkDirty(true);
                if (!forge.IsBurning) throw new TaskFail("the forge did not catch fire");
                Progress("lit the forge");
            }
            // The piece into the forge.
            if (forge.WorkItemSlot.Empty)
            {
                ItemSlot from = null;
                if (!bot.RightHandItemSlot.Empty && isPiece(bot.RightHandItemSlot.Itemstack)) from = bot.RightHandItemSlot;
                else
                {
                    int k = BagFind(isPiece);
                    if (k >= 0) from = bag[k];
                }
                if (from == null) throw new TaskFail("I lost the piece to forge");
                if (from.TryPutInto(sapi.World, forge.WorkItemSlot, 1) <= 0) throw new TaskFail("the forge does not take " + CodeOf(from));
                from.MarkDirty();
                // A batch, as a player loads the forge: more cold ingots of the same kind onto the first (the game's forge takes
                // up to 4 of one stack and heats them all at once, so a heat costs the same fuel and time for 1 ingot or 4).
                ItemStack first = forge.WorkItemSlot.Itemstack;
                if (stack > 1 && first != null && first.Collectible is ItemIngot && !first.Attributes.HasAttribute("voxels"))
                {
                    int cap = Math.Min(ForgeStackMax, stack);
                    while (forge.WorkItemSlot.StackSize < cap)
                    {
                        int k = BagFind(st => st.Collectible == first.Collectible && !st.Attributes.HasAttribute("voxels"));
                        if (k < 0 || bag[k].TryPutInto(sapi.World, forge.WorkItemSlot, 1) <= 0) break;
                    }
                    if (forge.WorkItemSlot.StackSize > 1) Progress("put " + forge.WorkItemSlot.StackSize + " " + CodeOf(forge.WorkItemSlot) + " into the forge to heat together");
                }
                SaveBag();
                SyncGear();
                sapi.World.PlaySoundAt(IngotSound, at.X, at.Y, at.Z, null, true, 16, 1f);
                forge.MarkDirty(true);
            }
            else if (!isPiece(forge.WorkItemSlot.Itemstack)) throw new TaskFail("the forge holds " + CodeOf(forge.WorkItemSlot) + ", not my piece");
            if (loadOnly)
            {
                Progress("put the next " + CodeOf(forge.WorkItemSlot) + " into the forge to heat meanwhile");
                yield break;
            }
            // Heat, pumping the bellows when there are any.
            var bellows = new List<BlockEntityBellows>();
            foreach (BlockFacing f in BlockFacing.HORIZONTALS)
            {
                var b = BlockEntityAt<BlockEntityBellows>(forgePos.AddCopy(f));
                if (b != null) bellows.Add(b);
            }
            double start = Seconds, nextPump = 0, lastRise = Seconds;
            float best = 0;
            int pumps = 0, relit = 0;
            while (true)
            {
                forge = BlockEntityAt<BlockEntityForge>(forgePos);
                if (forge == null) throw new TaskFail("the forge is gone");
                ItemStack piece = forge.WorkItemSlot.Itemstack;
                if (piece == null || !isPiece(piece)) throw new TaskFail("someone removed or changed the piece in the forge");
                float temp = piece.Collectible.GetTemperature(sapi.World, piece);
                float max = forge.MaxTemperature * (bellows.Count > 0 ? 1.6f : 1f);
                // As hot as the forge gives, but no more than the metal needs: copper works from 542 °C, and a coal forge
                // with no bellows gives 700 (19.10 e305: Михаил's copper «does not get hot enough (700 °C, needs 760 °C)»,
                // 20 times in an hour — 760 was asked of every metal). want: an exact heat (quenching).
                float workable = WorkableFrom(piece);
                float target = want > 0 ? want : Math.Max(workable + 150, Math.Min(1150, max - 40));
                if (temp >= target) break;
                if (temp > best + 5) { best = temp; lastRise = Seconds; }
                // The coals kept in as a smith does (14.10 Михаил: «the forge went out at 701 °C» — the fuel burnt down in
                // the middle of a heat): a piece from the bag before the last one burns out, a fire gone out lit again.
                if (forge.FuelLevel < 1.5f)
                {
                    int k = BagFind(fuel);
                    if (k >= 0 && bag[k].TryPutInto(sapi.World, forge.FuelSlot, 1) > 0)
                    {
                        SaveBag();
                        sapi.World.PlaySoundAt(CharcoalSound, at.X, at.Y, at.Z, null, true, 16, 1f);
                        forge.MarkDirty(true);
                        Progress("put more fuel into the forge at " + (int)temp + " °C");
                    }
                }
                if (!forge.IsBurning && relit < 3 && forge.CanIgnite && Equip(IsIgniter))
                {
                    forge.TryIgnite();
                    forge.MarkDirty(true);
                    relit++;
                    if (forge.IsBurning) Progress("lit the forge again at " + (int)temp + " °C");
                }
                if (!forge.IsBurning) throw new TaskFail("the forge went out at " + (int)temp + " °C"
                    + (BagFind(fuel) < 0 ? ": no more fuel in my bag" : !IsIgniter(bot.RightHandItemSlot.Itemstack) ? ": no fire starter or lit torch to light it again" : ""));
                if (Seconds - lastRise > 25)
                {
                    if (want <= 0 && temp >= workable + 100) break;     // ordinary smithing can use this heat; treatment cannot
                    throw new TaskFail("the forge does not get hot enough for " + CodeOf(piece) + " (" + (int)temp + " °C, it works from "
                        + (int)workable + " °C" + (want > 0 ? ", needs " + (int)target + " °C" : "") + "): "
                        + (bellows.Count == 0 ? "bellows by the forge, or " : "") + "a hotter fuel (charcoal 750, coke 800; coal 700)"
                        + (bellows.Count > 0 ? ", the bellows worked" : ""));
                }
                if (bellows.Count > 0 && Seconds >= nextPump)
                {
                    // Crude bellows wear out (BEBehaviorDurability: 500 pumps, then the game breaks them): one gone is said,
                    // not taken for a forge too weak (17.11 bloom-hand stand: «the forge does not get hot enough», the bellows
                    // lay broken).
                    int had = bellows.Count;
                    bellows.RemoveAll(b => BlockEntityAt<BlockEntityBellows>(b.Pos) != b);
                    if (bellows.Count < had && bellows.Count == 0)
                        throw new TaskFail("the bellows by the forge at " + P(forgePos) + " broke, worn out by pumping (crude bellows last 500 pumps), at "
                            + (int)temp + " °C: new bellows are needed by the forge (craft bellows, then place them beside it)");
                    foreach (BlockEntityBellows b in bellows)
                    {
                        var wear = b.GetBehavior<BEBehaviorDurability>();
                        if (wear != null && wear.RemainingDurability > 0 && wear.RemainingDurability % 50 == 0 && wear.RemainingDurability <= 150)
                            Progress("the bellows at " + P(b.Pos) + " are wearing out: " + wear.RemainingDurability + " pumps left");
                    }
                    nextPump = Seconds + 1.4;
                    // The game moves bellows only on the client of the player who pumps them, so players do not see a
                    // server mod's pumping: the bot turns to the bellows (in turn, if more) and works them with its arm.
                    BlockEntityBellows worked = bellows[pumps++ % bellows.Count];
                    FaceTowards(new Vec3d(worked.Pos.X + 0.5, worked.Pos.Y + 0.5, worked.Pos.Z + 0.5));
                    PlayAnim("interactstatic");
                    sapi.Event.RegisterCallback(dt => StopAnim("interactstatic"), 700);
                    foreach (BlockEntityBellows b in bellows) b.Interact(null);
                    sapi.World.PlaySoundAt(BellowsSound, at.X, at.Y, at.Z, null, true, 16, 0.6f);
                }
                if ((int)(Seconds - start) % 10 == 0)
                {
                    // How many lie heating and how many more are carried (24.11 e290: «я сама не знала, сколько их лежит»).
                    int more = BagCount(st => st.Collectible == piece.Collectible);
                    job.Status = "heating " + piece.StackSize + " " + CodeOf(piece) + " in the forge at " + P(forgePos) + ": " + (int)temp + " °C of " + (int)target
                        + (more > 0 ? "; " + more + " more in my bag" : "");
                }
                if (Seconds - start > 300) throw new TaskFail("heating takes too long (" + (int)temp + " °C)");
                yield return 0.25;
            }
            // Out with the tongs: the hot piece into the right hand, the tool there into the bag.
            Unequip();
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            if (BlockEntityAt<BlockEntityForge>(forgePos) != forge) throw new TaskFail("the forge changed while taking the piece out");
            if (!isPiece(forge.WorkItemSlot.Itemstack)) throw new TaskFail("someone removed or changed the piece in the forge");
            ItemStack hot = forge.WorkItemSlot.TakeOut(1);
            forge.WorkItemSlot.MarkDirty();
            forge.MarkDirty(true);
            bot.RightHandItemSlot.Itemstack = hot;
            bot.RightHandItemSlot.MarkDirty();
            SyncGear();
            sapi.World.PlaySoundAt(IngotSound, at.X, at.Y, at.Z, null, true, 16, 1f);
            Progress("took " + CodeOf(hot) + " out of the forge at " + (int)hot.Collectible.GetTemperature(sapi.World, hot) + " °C");
        }

        static readonly FieldInfo AnvilWorkItem = typeof(BlockEntityAnvil).GetField("workItemStack", BindingFlags.NonPublic | BindingFlags.Instance);
        static readonly MethodInfo AnvilRegenMesh = typeof(BlockEntityAnvil).GetMethod("RegenMeshAndSelectionBoxes", BindingFlags.NonPublic | BindingFlags.Instance);
        static readonly MethodInfo MatchingRecipes = typeof(IAnvilWorkable).GetMethod("GetMatchingRecipes");

        static int MetalDeficit(BlockEntityAnvil anvil)
        {
            var recipe = anvil.SelectedRecipe;
            if (anvil.WorkItemStack == null || recipe == null || recipe.Voxels == null) return 0;
            int need = 0, have = 0;
            for (int x = 0; x < 16; x++)
                for (int y = 0; y < 6; y++)
                    for (int z = 0; z < 16; z++)
                    {
                        if (y < recipe.Voxels.GetLength(1) && recipe.Voxels[x, y, z]) need++;
                        if (anvil.Voxels[x, y, z] == (byte)EnumVoxelMaterial.Metal) have++;
                    }
            return Math.Max(0, need - have);
        }

        /// <summary>Add one real hot ingot to the existing shape, as the game's TryPut does.</summary>
        IEnumerable<object> AddSmithMetal(BlockPos anvilPos, BlockPos forgePos,
                                          Action<BlockEntityAnvil> checkAnvil, Action used)
        {
            var original = BlockEntityAt<BlockEntityAnvil>(anvilPos);
            checkAnvil(original);
            ItemStack piece = original.WorkItemStack;
            if (piece == null || MetalDeficit(original) == 0) yield break;
            int recipeId = original.SelectedRecipeId;
            string metal = piece.Collectible.Variant["metal"];
            string domain = piece.Collectible.Attributes == null ? "game" :
                piece.Collectible.Attributes["baseMaterialDomain"].AsString("game");
            Item ingot = sapi.World.GetItem(AssetLocation.Create("ingot-" + metal, domain));
            if (ingot == null || !(ingot is ItemIngot)) throw new TaskFail("no additional ingot for " + metal);
            System.Func<ItemStack, bool> matching = st => st != null && st.Collectible == ingot;
            Action unchanged = () =>
            {
                var current = BlockEntityAt<BlockEntityAnvil>(anvilPos);
                if (current != original || current.WorkItemStack != piece || current.SelectedRecipeId != recipeId)
                    throw new TaskFail("the workpiece changed while preparing additional metal");
                checkAnvil(current);
            };
            var forge = BlockEntityAt<BlockEntityForge>(forgePos);
            if (forge == null) throw new TaskFail("the forge is gone");
            if (!forge.WorkItemSlot.Empty && !matching(forge.WorkItemSlot.Itemstack))
                throw new TaskFail("the forge holds another workpiece, cannot heat the additional " + metal + " ingot");
            if (forge.WorkItemSlot.Empty && BagFind(matching) < 0 && !matching(bot.RightHandItemSlot.Itemstack))
            {
                foreach (object s in FetchTo("=" + ingot.Code.ToShortString(), false, 16))
                {
                    yield return s;
                    unchanged();
                }
            }
            Progress("preparing additional " + metal + " ingot; " + MetalDeficit(original) + " metal voxels missing");
            foreach (object s in HeatAtForge(forgePos, matching))
            {
                yield return s;
                unchanged();
            }
            Vec3d top = new Vec3d(anvilPos.X + 0.5, anvilPos.Y + 0.7, anvilPos.Z + 0.5);
            foreach (object s in WalkTo(top, 1.8))
            {
                yield return s;
                unchanged();
            }
            unchanged();
            if (MetalDeficit(original) == 0) { Unequip(); yield break; }
            FaceTowards(top);
            ItemSlot hand = bot.RightHandItemSlot;
            ItemStack hot = hand.Itemstack;
            IAnvilWorkable workable = hot == null ? null : hot.Collectible.GetCollectibleInterface<IAnvilWorkable>();
            if (!matching(hot) || workable == null || !workable.CanWork(hot))
                throw new TaskFail("the additional ingot is missing or too cold");
            if (workable.GetRequiredAnvilTier(hot) > original.OwnMetalTier)
                throw new TaskFail("this anvil is too weak for the additional ingot");
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            unchanged();
            if (hand.Itemstack != hot || !matching(hot) || !workable.CanWork(hot))
                throw new TaskFail("the additional ingot changed or cooled while placing it");
            if (MetalDeficit(original) == 0) { Unequip(); yield break; }
            // The game's method preserves the existing work item/recipe, adds
            // only the ingot's actual voxels and can refuse a different metal.
            if (workable.TryPlaceOn(hot, original) == null)
                throw new TaskFail("cannot add this ingot to the existing shape; more hammering may be needed");
            hand.TakeOut(1);
            hand.MarkDirty();
            SyncGear();
            if (AnvilRegenMesh != null) AnvilRegenMesh.Invoke(original, null);
            original.CheckIfFinished(null);
            original.MarkDirty(true);
            sapi.World.PlaySoundAt(IngotSound, top.X, top.Y, top.Z, null, true, 16, 1f);
            used();
            Progress("added 1 " + metal + " ingot to the existing workpiece");
        }

        /// <summary>What a player's click with the hot piece on the anvil does (BlockEntityAnvil.TryPut).</summary>
        IEnumerable<object> PlaceOnAnvil(BlockPos anvilPos, string recipeWant)
        {
            Vec3d top = new Vec3d(anvilPos.X + 0.5, anvilPos.Y + 0.7, anvilPos.Z + 0.5);
            foreach (object s in WalkTo(top, 1.8)) yield return s;
            FaceTowards(top);
            var anvil = BlockEntityAt<BlockEntityAnvil>(anvilPos);
            if (anvil == null) throw new TaskFail("the anvil is gone");
            if (anvil.WorkItemStack != null) throw new TaskFail("the anvil became occupied while heating my piece");
            ItemSlot hand = bot.RightHandItemSlot;
            ItemStack stack = hand.Itemstack;
            IAnvilWorkable w = stack == null ? null : stack.Collectible.GetCollectibleInterface<IAnvilWorkable>();
            if (w == null) throw new TaskFail("what I hold cannot be worked on an anvil");
            int tier = w.GetRequiredAnvilTier(stack);
            if (tier > anvil.OwnMetalTier) throw new TaskFail("this anvil is too weak: " + CodeOf(stack) + " needs a tier " + tier + " anvil (bronze or better)");
            if (!w.CanWork(stack)) throw new TaskFail(CodeOf(stack) + " is too cold to work");
            // The recipe first, as a player picks it in the anvil's window: the piece goes down only once it is known.
            var recipes = MatchingRecipes.Invoke(w, new object[] { stack }) as System.Collections.IList;
            int chosen = ChooseSmithRecipe(recipes, stack.Attributes.GetInt("selectedRecipeId", -1), recipeWant);
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            if (BlockEntityAt<BlockEntityAnvil>(anvilPos) != anvil || anvil.WorkItemStack != null)
                throw new TaskFail("the anvil changed while placing the piece");
            ItemStack placed = w.TryPlaceOn(stack, anvil);
            if (placed == null) throw new TaskFail("the anvil is occupied");
            if (anvil.WorkItemStack == null)
            {
                AnvilWorkItem.SetValue(anvil, placed);
                anvil.rotation = placed.Attributes.GetInt("rotation");
            }
            anvil.SelectedRecipeId = chosen;
            hand.TakeOut(1);
            hand.MarkDirty();
            SyncGear();
            if (AnvilRegenMesh != null) AnvilRegenMesh.Invoke(anvil, null);
            anvil.CheckIfFinished(null);
            anvil.MarkDirty();
            sapi.World.PlaySoundAt(IngotSound, top.X, top.Y, top.Z, null, true, 16, 1f);
        }

        /// <summary>The voxels of one ingot on the anvil (the game's ingot workpiece; WorkRecipeCatalog counts the same).</summary>
        const int IngotVoxels = 42;

        static int SmithVoxels(SmithingRecipe r)
        {
            int count = 0;
            if (r != null && r.Voxels != null) foreach (bool v in r.Voxels) if (v) count++;
            return count;
        }

        /// <summary>How many of the thing one ingot's worth of work gives: the recipe's output over the ingots it takes.</summary>
        static double SmithYieldPerIngot(SmithingRecipe r)
        {
            int made = r.Output == null || r.Output.ResolvedItemstack == null ? 1 : Math.Max(1, r.Output.ResolvedItemstack.StackSize);
            return made / (double)Math.Max(1, (SmithVoxels(r) + IngotVoxels - 1) / IngotVoxels);
        }

        /// <summary>
        /// The recipe a piece goes onto the anvil with, as a player picks it in the anvil's window: the one a worked piece
        /// carries; else exactly what it makes (15.10: the chain planner names outputs, and «hammerhead-iron» is a part of
        /// «helvehammerhead-iron») — of several that make the same thing, the one that gives the most from an ingot (24.11
        /// «Проба» e291: copper arrowheads have a recipe of 6 and one of 9 from the same ingot, the first was taken every
        /// time though the player asked for 9); else by its name (6arrowheads, 9arrowheads, 4setsofnails) or by what it
        /// makes, the whole word first. Throws «which one?» when the word fits several different things.
        /// </summary>
        static int ChooseSmithRecipe(System.Collections.IList recipes, int carried, string recipeWant)
        {
            int chosen = -1;
            if (recipes != null)
            {
                foreach (object o in recipes)
                    if (((SmithingRecipe)o).RecipeId == carried)
                    {
                        if (!SmithRecipeMatches((SmithingRecipe)o, recipeWant))
                            throw new TaskFail("the carried workpiece has another recipe; requested " + recipeWant);
                        chosen = carried;
                    }
                if (chosen < 0 && recipeWant != null)
                {
                    string exact = recipeWant.ToLowerInvariant().Replace("game:", "");
                    double best = -1;
                    foreach (object o in recipes)
                    {
                        var r = (SmithingRecipe)o;
                        if (r.Output == null || r.Output.ResolvedItemstack == null || r.Output.ResolvedItemstack.Collectible.Code.Path != exact) continue;
                        double y = SmithYieldPerIngot(r);
                        if (y > best) { best = y; chosen = r.RecipeId; }
                    }
                }
                if (chosen < 0 && recipeWant != null)
                {
                    // By its name (4 sets of nails = 4setsofnails) or by what it makes (metalnailsandstrips): the whole word first
                    // («axehead» is a part of «pickaxehead»), and several different things that fit — which one, not the first
                    // (23.10, as the clay mold of the anvil formed for «toolmold»).
                    var hits = new List<SmithingRecipe>();
                    foreach (object o in recipes)
                        if (SmithRecipeMatches((SmithingRecipe)o, recipeWant)) hits.Add((SmithingRecipe)o);
                    double best = -1;
                    foreach (SmithingRecipe r in hits)
                        if (SmithRecipeWhole(r, recipeWant) && SmithYieldPerIngot(r) > best) { best = SmithYieldPerIngot(r); chosen = r.RecipeId; }
                    if (chosen < 0 && hits.Count == 1) chosen = hits[0].RecipeId;
                    if (chosen < 0 && hits.Count > 1)
                    {
                        var names = new List<string>();
                        foreach (SmithingRecipe r in hits) names.Add(r.Name == null ? "?" : r.Name.Path.Replace(" ", ""));
                        throw new TaskFail("which one? «" + recipeWant + "» fits several: recipe= one of " + string.Join(", ", names.ToArray()));
                    }
                }
                if (chosen < 0 && recipes.Count == 1 && string.IsNullOrWhiteSpace(recipeWant)) chosen = ((SmithingRecipe)recipes[0]).RecipeId;
            }
            if (chosen < 0)
            {
                var names = new List<string>();
                if (recipes != null) foreach (object o in recipes) names.Add(((SmithingRecipe)o).Name == null ? "?" : ((SmithingRecipe)o).Name.Path.Replace(" ", ""));
                throw new TaskFail("which thing to make from it? recipe= one of: " + string.Join(", ", names.ToArray()));
            }
            return chosen;
        }

        /// <summary>
        /// How many ingots one piece of this order takes, from the recipe the anvil would choose for a cold ingot of `what`
        /// (0: not an ingot, or not known). For SmithMany's batches when the order did not say ingots= (24.11 «Проба» e290:
        /// «smith what=ingot-copper recipe=arrowhead-copper n=7» heated the 7 ingots one by one; the player: «грей сразу по 4»).
        /// </summary>
        int SmithIngotsPerPiece(string what, string recipeWant)
        {
            string code = (what ?? "").TrimStart('=');
            if (!code.StartsWith("ingot-") || code.Contains("|")) return 0;
            Item ingot = sapi.World.GetItem(new AssetLocation(code));
            if (ingot == null) return 0;
            var stack = new ItemStack(ingot);
            IAnvilWorkable w = ingot.GetCollectibleInterface<IAnvilWorkable>();
            var recipes = w == null ? null : MatchingRecipes.Invoke(w, new object[] { stack }) as System.Collections.IList;
            if (recipes == null || recipes.Count == 0) return 0;
            int id;
            try { id = ChooseSmithRecipe(recipes, -1, recipeWant); }
            catch (TaskFail) { return 0; }           // the anvil says which one when the piece goes onto it
            foreach (object o in recipes)
                if (((SmithingRecipe)o).RecipeId == id) return Math.Max(1, (SmithVoxels((SmithingRecipe)o) + IngotVoxels - 1) / IngotVoxels);
            return 0;
        }

        /// <summary>Blows until the piece is finished or too cold; calls onHit per blow (quiet: no «hammering» progress, the
        /// caller tells it its own way).</summary>
        IEnumerable<object> Hammer(BlockPos anvilPos, System.Action onHit, Action<BlockEntityAnvil> checkAnvil, Action needMetal, bool quiet = false)
        {
            Vec3d top = new Vec3d(anvilPos.X + 0.5, anvilPos.Y + 0.7, anvilPos.Z + 0.5);
            foreach (object s in WalkTo(top, 1.8)) yield return s;
            int n = 0;
            try
            {
                while (true)
                {
                    var anvil = BlockEntityAt<BlockEntityAnvil>(anvilPos);
                    if (anvil == null || anvil.WorkItemStack == null || !anvil.CanWorkCurrent) yield break;
                    checkAnvil(anvil);
                    ItemSlot hammer = bot.RightHandItemSlot;
                    if (hammer.Empty || hammer.Itemstack.Collectible.Tool != EnumTool.Hammer) throw new TaskFail("my hammer broke");
                    FaceTowards(top);
                    // A player's blow: the swing (about 0.75 s), the hit two thirds in.
                    PlayAnim("smithingwide", 1.33f);
                    yield return 0.5;
                    var current = BlockEntityAt<BlockEntityAnvil>(anvilPos);
                    if (current != anvil || current.WorkItemStack == null) throw new TaskFail("the workpiece changed during the hammer swing");
                    checkAnvil(current);
                    string blow = SmithBlow(anvil);
                    if (blow == "short") { needMetal(); yield break; }
                    if (AnvilRegenMesh != null) AnvilRegenMesh.Invoke(anvil, null);
                    anvil.CheckIfFinished(null);
                    anvil.MarkDirty();
                    if (blow == "done" && anvil.WorkItemStack != null) throw new TaskFail("the piece looks done but the anvil does not take it as finished");
                    float pitch = 0.9f + (float)sapi.World.Rand.NextDouble() * 0.2f;
                    sapi.World.PlaySoundAt(AnvilHitSound, top.X, top.Y, top.Z, null, pitch, 16f, 0.6f);
                    hammer.Itemstack.Collectible.DamageItem(sapi.World, bot, hammer);
                    hammer.MarkDirty();
                    onHit();
                    n++;
                    if (n % 8 == 0 && !quiet)
                    {
                        SyncGear();
                        ItemStack wi = anvil.WorkItemStack;
                        if (wi != null) Progress("hammering: " + n + " blows, " + VoxelsLeft(anvil) + " voxels to go, " + (int)wi.Collectible.GetTemperature(sapi.World, wi) + " °C");
                    }
                    yield return 0.28;
                    StopAnim("smithingwide");
                }
            }
            finally
            {
                StopAnim("smithingwide");
                SyncGear();
            }
        }

        /// <summary>
        /// One blow by the recipe, as a smith works a piece (the game's helve hammer does the same for plates): slag knocked
        /// off first, then metal from where the recipe has none moved into the lowest gap of the recipe, then what is left
        /// over in the recipe's layers split off. No metal out of nothing: "short" when the piece has too little; "done"
        /// when there is nothing left to do; null after a change.
        /// </summary>
        static string SmithBlow(BlockEntityAnvil anvil)
        {
            SmithingRecipe r = anvil.SelectedRecipe;
            if (r == null || r.Voxels == null) return "done";
            anvil.rotation = 0;
            byte[,,] v = anvil.Voxels;
            bool[,,] want = r.Voxels;
            int layers = Math.Min(Math.Min(6, r.QuantityLayers), want.GetLength(1));
            for (int y = 5; y >= 0; y--)
                for (int x = 0; x < 16; x++)
                    for (int z = 0; z < 16; z++)
                        if (v[x, y, z] == (byte)EnumVoxelMaterial.Slag) { v[x, y, z] = 0; return null; }
            for (int y = 0; y < layers; y++)
            {
                for (int x = 0; x < 16; x++)
                {
                    for (int z = 0; z < 16; z++)
                    {
                        if (!want[x, y, z] || v[x, y, z] != 0) continue;
                        for (int fy = 5; fy >= 0; fy--)
                            for (int fx = 0; fx < 16; fx++)
                                for (int fz = 0; fz < 16; fz++)
                                {
                                    bool needed = fy < layers && want[fx, fy, fz];
                                    if (needed || v[fx, fy, fz] != (byte)EnumVoxelMaterial.Metal) continue;
                                    v[fx, fy, fz] = 0;
                                    v[x, y, z] = (byte)EnumVoxelMaterial.Metal;
                                    return null;
                                }
                        return "short";
                    }
                }
            }
            for (int y = layers - 1; y >= 0; y--)
                for (int x = 0; x < 16; x++)
                    for (int z = 0; z < 16; z++)
                        if (!want[x, y, z] && v[x, y, z] != 0) { v[x, y, z] = 0; return null; }
            return "done";
        }

        static int VoxelsLeft(BlockEntityAnvil a)
        {
            SmithingRecipe r = a.SelectedRecipe;
            if (r == null || r.Voxels == null) return -1;
            int n = 0;
            for (int x = 0; x < 16; x++)
            {
                for (int y = 0; y < 6; y++)
                {
                    for (int z = 0; z < 16; z++)
                    {
                        bool want = y < r.Voxels.GetLength(1) && r.Voxels[x, y, z];
                        byte v = a.Voxels[x, y, z];
                        n += want ? (v == 0 ? 1 : v == 2 ? 2 : 0) : (v != 0 ? 1 : 0);
                    }
                }
            }
            return n;
        }

        /// <summary>Takes the cooled piece off the anvil into the right hand (the game keeps its shape on the item).</summary>
        IEnumerable<object> TakeOffAnvil(BlockPos anvilPos, Action<BlockEntityAnvil> checkAnvil)
        {
            Vec3d top = new Vec3d(anvilPos.X + 0.5, anvilPos.Y + 0.7, anvilPos.Z + 0.5);
            foreach (object s in WalkTo(top, 1.8)) yield return s;
            FaceTowards(top);
            var anvil = BlockEntityAt<BlockEntityAnvil>(anvilPos);
            if (anvil == null || anvil.WorkItemStack == null) yield break;
            var lying = new HashSet<long>();
            foreach (EntityItem e in GroundItems(top, 3, st => true)) lying.Add(e.EntityId);
            Unequip();
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            var current = BlockEntityAt<BlockEntityAnvil>(anvilPos);
            if (current != anvil || current.WorkItemStack == null) throw new TaskFail("the workpiece changed while taking it off the anvil");
            checkAnvil(current);
            anvil.ditchWorkItemStack(null);         // spawns it on the anvil, with its voxels in the item
            foreach (EntityItem e in GroundItems(top, 3, st => true))
            {
                if (lying.Contains(e.EntityId)) continue;
                bot.RightHandItemSlot.Itemstack = e.Itemstack.Clone();
                bot.RightHandItemSlot.MarkDirty();
                e.Die(EnumDespawnReason.PickedUp);
                SyncGear();
                break;
            }
            if (bot.RightHandItemSlot.Empty) throw new TaskFail("lost the piece when taking it off the anvil");
        }
    }
}
