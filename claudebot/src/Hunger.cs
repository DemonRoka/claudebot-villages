using System;
using System.Collections.Generic;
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
    /// A body that needs food, as a player's: the game's own hunger (saturation drains with work, starving hurts),
    /// healing only when fed, eating from the bag when hungry (single foods and meals from a pot), asking a player for
    /// food when there is none. Death drops what it carries; it comes back at its temporal gear's spot or at the world
    /// spawn, as a player does.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        EntityBehaviorHunger Hunger => bot == null ? null : bot.GetBehavior<EntityBehaviorHunger>();

        /// <summary>The game's hunger on the bot's body (playerbot has none): added each time the entity appears.</summary>
        void AttachHunger()
        {
            if (bot == null) return;
            HungerRateChanged();
            if (bot.GetBehavior("hunger") != null) return;
            try
            {
                EntityBehavior hb = sapi.ClassRegistry.CreateEntityBehavior(bot, "hunger");
                hb.Initialize(bot.Properties, JsonObject.FromJson("{ currentsaturation: 1500, maxsaturation: 1500 }"));
                bot.AddBehavior(hb);
            }
            catch (Exception e)
            {
                Log("could not give the bot hunger: " + e.Message);
            }
        }

        /// <summary>
        /// How fast it gets hungry: the list's hunger= times the manager's hungerScale (every bot, the admin panel) times a
        /// player's pace, as the body's "hungerrate" stat (the game's hunger multiplies by it; a stat set anew reads 1 plus
        /// the modifiers).
        /// </summary>
        internal void HungerRateChanged()
        {
            if (bot == null) return;
            double scale = mgr == null ? 1 : mgr.HungerScale;
            bot.Stats.Set("hungerrate", "claudebot", (float)(def.Hunger * scale - 1), false);
        }

        // ---- eating ----

        double eatUntil, askedForFoodAt = -1000;
        ItemStack eatingWas;                 // reference only: the old hand remains owned by a persisted bag slot
        int eatingRestoreSlot = -1;
        bool eatingMeal;

        static float SpoilOf(IWorldAccessor w, ItemSlot slot)
        {
            TransitionState ts = slot.Itemstack.Collectible.UpdateAndGetTransitionState(w, slot, EnumTransitionType.Perish);
            return ts == null ? 0f : ts.TransitionLevel;
        }

        /// <summary>How much a bag stack would feed: satiety after spoilage; poison or rot counts as nothing.</summary>
        float FoodValue(ItemSlot slot)
        {
            if (slot == null || slot.Empty) return 0;
            ItemStack st = slot.Itemstack;
            var meal = st.Block as BlockMeal;
            if (meal == null)
            {
                // Spoilage first, as the game updates it before a player eats: food gone fully rotten turns into rot
                // here, or, a stack too small to leave a piece of rot, empties the slot (11.11 e1, «Проба»: two
                // redcurrants vanished between the satiety and the spoilage, and the next look at the stack in
                // FoodWorth threw NullReferenceException — the whole eat order failed).
                float spoil = SpoilOf(sapi.World, slot);
                if (slot.Empty) return 0;
                st = slot.Itemstack;
                FoodNutritionProperties np = st.Collectible.GetNutritionProperties(sapi.World, st, bot);
                if (np == null || np.Satiety <= 0 || np.Health < 0) return 0;
                return np.Satiety * Math.Max(0f, 1f - spoil);
            }
            {
                // A pie is eaten a slice at a time and not raw (BlockPie.canEat): a whole one is cut first (Baking.cs).
                var pie = meal as BlockPie;
                if (pie != null && (pie.State == "raw" || st.Attributes.GetAsInt("pieSize", 0) > 1)) return 0;
                FoodNutritionProperties[] parts = meal.GetContentNutritionProperties(sapi.World, slot, bot);
                if (parts == null) return 0;
                float sum = 0;
                foreach (FoodNutritionProperties p in parts) if (p != null && p.Health >= 0) sum += p.Satiety;
                return sum * Math.Max(0.1f, meal.GetQuantityServings(sapi.World, st));
            }
        }

        ItemSlot FoodSlot(int index) => index == bag.Count ? bot.RightHandItemSlot : bag[index];

        const float SoonRotHours = 72;      // food that rots within three game days (fresh berries: 60 h) is eaten first

        /// <summary>Game hours till the stack is rot (fresh hours left, then the spoiling stretch), or MaxValue.</summary>
        float HoursToRot(ItemSlot slot)
        {
            if (slot.Empty) return float.MaxValue;
            TransitionState ts = slot.Itemstack.Collectible.UpdateAndGetTransitionState(sapi.World, slot, EnumTransitionType.Perish);
            if (ts == null) return float.MaxValue;
            return Math.Max(0f, ts.FreshHoursLeft) + Math.Max(0f, 1f - ts.TransitionLevel) * ts.TransitionHours;
        }

        /// <summary>How empty a food group of the body is, 0 (full) .. 1 (empty): each full group gives +2.5 health.</summary>
        static float GroupNeed(EntityBehaviorHunger h, EnumFoodCategory cat)
        {
            if (h == null || h.MaxSaturation <= 0) return 0;
            float level;
            switch (cat)
            {
                case EnumFoodCategory.Fruit: level = h.FruitLevel; break;
                case EnumFoodCategory.Vegetable: level = h.VegetableLevel; break;
                case EnumFoodCategory.Protein: level = h.ProteinLevel; break;
                case EnumFoodCategory.Grain: level = h.GrainLevel; break;
                case EnumFoodCategory.Dairy: level = h.DairyLevel; break;
                default: return 0;
            }
            return GameMath.Clamp(1f - level / h.MaxSaturation, 0f, 1f);
        }

        /// <summary>
        /// What eating the stack gives the body now, as a player weighs it: the satiety that still fits the stomach (more is
        /// lost: the game caps saturation at the maximum, and a single piece is eaten whole), each part counted up to twice
        /// for a food group the body lacks. Out: the satiety that would be lost (a meal is eaten only as far as it fits).
        /// </summary>
        float FoodWorth(ItemSlot slot, float v, out float lost)
        {
            lost = 0;
            if (slot == null || slot.Empty) return 0;
            EntityBehaviorHunger h = Hunger;
            if (h == null) return v;
            float room = Math.Max(0f, h.MaxSaturation - h.Saturation);
            ItemStack st = slot.Itemstack;
            var meal = st.Block as BlockMeal;
            if (meal != null)
            {
                FoodNutritionProperties[] parts = meal.GetContentNutritionProperties(sapi.World, slot, bot);
                float total = 0, weighted = 0;
                if (parts != null)
                    foreach (FoodNutritionProperties p in parts)
                    {
                        if (p == null || p.Health < 0) continue;
                        total += p.Satiety;
                        weighted += p.Satiety * (1 + GroupNeed(h, p.FoodCategory));
                    }
                return total <= 0 ? 0 : Math.Min(v, room) * weighted / total;
            }
            FoodNutritionProperties np = st.Collectible.GetNutritionProperties(sapi.World, st, bot);
            lost = Math.Max(0f, v - room);
            return Math.Min(v, room) * (1 + (np == null ? 0 : GroupNeed(h, np.FoodCategory)));
        }

        /// <summary>
        /// The carried food to eat now; bag.Count denotes the right hand. As a player picks it: first what rots within three
        /// days (the soonest), then what is worth most — the satiety that fits the stomach, more for a food group the body
        /// lacks (02.11, «голод как у игрока» п. 7: it picked by satiety alone, so the groups and their +2.5 health each
        /// stayed empty, and fresh food rotted in the bag while the lasting was eaten). A single piece that would mostly be
        /// lost to a nearly full stomach is left for later while the body is not hungry (п. 8); fitAlways (an order to eat)
        /// only ranks it lower.
        /// </summary>
        int BestFood(System.Func<ItemStack, bool> named, bool fitAlways = false)
        {
            EntityBehaviorHunger h = Hunger;
            bool hungry = h == null || h.MaxSaturation <= 0 || h.Saturation / h.MaxSaturation < MealFrom;
            int best = -1;
            float bestW = 0, bestRot = float.MaxValue;
            for (int i = 0; i <= bag.Count; i++)
            {
                ItemSlot slot = FoodSlot(i);
                if (slot.Empty || FoodIsReserved(slot.Itemstack) || (named != null && !named(slot.Itemstack))) continue;
                float v = FoodValue(slot);
                if (v <= 0 || slot.Empty) continue;
                float lost;
                float w = FoodWorth(slot, v, out lost);
                if (w <= 0) continue;
                if (!hungry && !fitAlways && lost > Math.Max(10f, 0.25f * v)) continue;
                float rot = HoursToRot(slot);
                bool soon = rot <= SoonRotHours, bestSoon = best >= 0 && bestRot <= SoonRotHours;
                bool better = best < 0
                    || soon && !bestSoon
                    || soon && bestSoon && (rot < bestRot - 1 || Math.Abs(rot - bestRot) <= 1 && w > bestW)
                    || !soon && !bestSoon && w > bestW;
                if (better)
                {
                    best = i;
                    bestW = w;
                    bestRot = rot;
                }
            }
            return best;
        }

        /// <summary>Starts eating: the food into the hand, the eating animation and sound; EatTick finishes it.</summary>
        bool StartEating(int bagIndex)
        {
            if (bagIndex < 0 || bagIndex > bag.Count || eatUntil > 0) return false;
            ItemSlot hand = bot.RightHandItemSlot;
            ItemSlot source = FoodSlot(bagIndex);
            if (source.Empty) return false;
            eatingWas = null;
            eatingRestoreSlot = -1;
            if (source != hand)
            {
                // Swap entire stacks. Both items stay in real, serialized slots,
                // including a full bag and a save/restart during the animation.
                ItemStack food = source.TakeOutWhole();
                source.Itemstack = hand.Empty ? null : hand.TakeOutWhole();
                eatingWas = source.Itemstack;
                eatingRestoreSlot = bagIndex;
                hand.Itemstack = food;
                source.MarkDirty();
            }
            hand.MarkDirty();
            SaveBag();
            SyncGear();
            eatingMeal = hand.Itemstack.Block is BlockMeal;
            eatUntil = Seconds + (eatingMeal ? 1.5 : 1.0);
            bot.AnimManager.StartAnimation("eat");
            sapi.Event.RegisterCallback(dt => { if (bot != null && eatUntil > 0) bot.PlayEntitySound("eat"); }, 500);
            return true;
        }

        /// <summary>Each tick while eating: crumbs, then the food's effect as the game gives it, and the hand back as it was.</summary>
        void EatTick()
        {
            if (eatUntil <= 0 || bot == null) return;
            ItemSlot hand = bot.RightHandItemSlot;
            if (!hand.Empty && sapi.World.Rand.NextDouble() < 0.3)
            {
                Vec3d mouth = bot.ServerPos.AheadCopy(0.4).XYZ.Add(bot.LocalEyePos.X, bot.LocalEyePos.Y - 0.4, bot.LocalEyePos.Z);
                sapi.World.SpawnCubeParticles(mouth, hand.Itemstack, 0.3f, 4, 0.5f);
            }
            if (Seconds < eatUntil) return;
            eatUntil = 0;
            bot.AnimManager.StopAnimation("eat");
            string ate = CodeOf(hand);
            if (!hand.Empty)
            {
                if (eatingMeal) EatMeal(hand);
                else EatSingle(hand);
            }
            // Restore only if the same item still owns that slot. A trade or other
            // inventory change must never cause a stale reference to duplicate it.
            if (eatingRestoreSlot >= 0 && eatingRestoreSlot < bag.Count
                && bag[eatingRestoreSlot].Itemstack == eatingWas)
            {
                ItemSlot original = bag[eatingRestoreSlot];
                ItemStack remainder = hand.Empty ? null : hand.TakeOutWhole();
                hand.Itemstack = original.Empty ? null : original.TakeOutWhole();
                original.Itemstack = remainder;
                original.MarkDirty();
            }
            eatingWas = null;
            eatingRestoreSlot = -1;
            hand.MarkDirty();
            SyncGear();
            SaveBag();
            EntityBehaviorHunger h = Hunger;
            Emit(Ev("bot", "msg", "ate " + ate + (h != null ? "; saturation " + (int)h.Saturation + "/" + (int)h.MaxSaturation : "")));
        }

        void EatSingle(ItemSlot slot)
        {
            float mul = Math.Max(0f, 1f - SpoilOf(sapi.World, slot));   // first: it may turn the stack to rot or empty the slot
            if (slot.Empty) return;
            ItemStack st = slot.Itemstack;
            FoodNutritionProperties np = st.Collectible.GetNutritionProperties(sapi.World, st, bot);
            if (np == null) return;
            bot.ReceiveSaturation(np.Satiety * mul, np.FoodCategory, 10f);
            ItemStack eaten = np.EatenStack == null ? null : np.EatenStack.ResolvedItemstack;
            slot.TakeOut(1);
            if (eaten != null)
            {
                ItemStack rest = PutInBag(eaten.Clone());
                if (rest != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
            }
            if (np.Health != 0)
            {
                bot.ReceiveDamage(new DamageSource { Source = EnumDamageSource.Internal, Type = np.Health > 0 ? EnumDamageType.Heal : EnumDamageType.Poison }, Math.Abs(np.Health * mul));
            }
            slot.MarkDirty();
        }

        /// <summary>A bowl of a meal: as much of it as the stomach takes (the game's BlockMeal needs a player for this).</summary>
        void EatMeal(ItemSlot slot)
        {
            var meal = slot.Itemstack.Block as BlockMeal;
            EntityBehaviorHunger h = Hunger;
            FoodNutritionProperties[] parts = meal.GetContentNutritionProperties(sapi.World, slot, bot);
            if (parts == null || h == null) return;
            float servings = meal.GetQuantityServings(sapi.World, slot.Itemstack);
            float total = 0;
            foreach (FoodNutritionProperties p in parts) if (p != null) total += p.Satiety;
            float frac = Math.Min(servings, GameMath.Clamp((h.MaxSaturation - h.Saturation) / Math.Max(1f, total), 0f, 1f));
            float heal = 0;
            foreach (FoodNutritionProperties p in parts)
            {
                if (p == null) continue;
                float s = frac * p.Satiety;
                bot.ReceiveSaturation(s, p.FoodCategory, Math.Min(1.3f, frac * 3) * 10f + s / 70f * 60f);
                heal += frac * p.Health;
            }
            if (heal != 0) bot.ReceiveDamage(new DamageSource { Source = EnumDamageSource.Internal, Type = heal > 0 ? EnumDamageType.Heal : EnumDamageType.Poison }, Math.Abs(heal));
            float left = servings - frac;
            if (left <= 0.01f)
            {
                string bowl = meal.Attributes == null ? null : meal.Attributes["eatenBlock"].AsString(null);
                Block b = bowl == null ? null : sapi.World.GetBlock(AssetLocation.Create(bowl, meal.Code.Domain));
                slot.Itemstack = b == null ? null : new ItemStack(b);
            }
            else meal.SetQuantityServings(sapi.World, slot.Itemstack, left);
            slot.MarkDirty();
        }

        const float MealFrom = 0.45f, MealTo = 0.70f, AskBelow = 0.33f;
        bool mealOn;

        // 12.11: «Тело не должно есть автоматически. ИИ должен самостоятельно решить, что ему нужно съесть». The body
        // eats by itself (HungerTick, the supper before a night) only while claudebots/<id>/autoeat exists: the service writes
        // it while the resident's agent is away and the fallback claudebots/autopilot-eats.json is on (eating.py).
        bool autoEatSeen;
        double autoEatAt = -1000;
        bool BodyEatsItself
        {
            get
            {
                if (Seconds - autoEatAt < 5) return autoEatSeen;
                autoEatAt = Seconds;
                try { autoEatSeen = System.IO.File.Exists(System.IO.Path.Combine(GamePaths.DataPath, "claudebots", def.Id.ToString(), "autoeat")); }
                catch { autoEatSeen = false; }
                return autoEatSeen;
            }
        }

        /// <summary>
        /// The bag's food eaten up to `to` of the saturation (before sleep: a night is long), piece by piece; how many eaten.
        /// </summary>
        IEnumerable<object> EatUpTo(float to, int[] ate)
        {
            if (!BodyEatsItself) yield break;   // (the agent eats before the night itself, 12.11)
            for (int guard = 0; guard < 12; guard++)
            {
                EntityBehaviorHunger h = Hunger;
                if (h == null || h.MaxSaturation <= 0 || h.Saturation / h.MaxSaturation >= to) yield break;
                while (eatUntil > 0) yield return 0.5;
                int food = BestFood(null);
                if (food < 0 || !StartEating(food)) yield break;
                ate[0]++;
                while (eatUntil > 0) yield return 0.5;
            }
        }

        /// <summary>
        /// Once a second: healing only as fast as a fed player heals; hungry (under MealFrom) it eats from the bag up to
        /// MealTo, and with nothing to eat (under a third full) it asks the player it works with (or anyone near) for food,
        /// now and then.
        /// </summary>
        void HungerTick(float dt)
        {
            if (bot == null || !bot.Alive) return;
            AttachHunger();
            EntityBehaviorHunger h = Hunger;
            if (h == null || h.MaxSaturation <= 0) return;
            float share = h.Saturation / h.MaxSaturation;
            bot.WatchedAttributes.SetFloat("regenSpeed", h.Saturation <= 0 ? 0f : GameMath.Clamp(share / 0.75f, 0f, 1f));
            // A meal, not a bite: from under MealFrom it eats piece after piece up to MealTo, as a player eats his fill
            // (23.10 «Древо мыслей», the player: a piece under a third and stop — the residents lived at the edge of hunger
            // and starved at the first trip without food).
            if (share < MealFrom) mealOn = true;
            else if (share >= MealTo) mealOn = false;
            if (!BodyEatsItself) return;    // its agent chooses its food and is woken by its hunger (brains.py)
            if (!mealOn || eatUntil > 0) return;
            int food = BestFood(null);
            if (food < 0 && SliceForFood()) food = BestFood(null);
            if (food >= 0)
            {
                StartEating(food);
                return;
            }
            mealOn = share < MealFrom;
            if (share >= AskBelow) return;
            if (Seconds - askedForFoodAt < (share < 0.1f ? 120 : 300)) return;
            askedForFoodAt = Seconds;
            // Needs are mechanical; the external AI chooses whom to ask and its own words.
            Emit(Ev("bot", "msg", "hungry: saturation " + (int)h.Saturation + "/" + (int)h.MaxSaturation
                + ", nothing unreserved to eat in the bag; cargo rules: " + FoodReserveJson().ToString(Newtonsoft.Json.Formatting.None)));
        }

        /// <summary>eat: something from the bag now (what= picks it), as a player eats when they choose.</summary>
        IEnumerable<object> EatSkill(JObject o)
        {
            string what = (string)o["what"];
            EntityBehaviorHunger h = Hunger;
            if (h != null && h.Saturation >= h.MaxSaturation - 1) throw new TaskFail("I am full (" + (int)h.Saturation + "/" + (int)h.MaxSaturation + ")");
            int i = BestFood(what == null ? null : Matcher(what), true);
            bool potWithoutBowl = false;
            string servedFrom = null;
            if (i < 0)
            {
                // No ready food, but a cooked pot with a meal in the bag (or one named by what=): as a player does, serve
                // a portion into an empty bowl (the right click) and eat that — one order (16.11 «Проба»: Путята could not
                // eat his porridge from the pot). A crock is served only when what= names it: crocks are the winter store.
                System.Func<ItemStack, bool> named = what == null ? null : Matcher(what);
                int src = ServeSource(named, what != null, what != null);
                if (src >= 0)
                {
                    if (BagFind(IsEmptyBowl) < 0) potWithoutBowl = true;
                    else
                    {
                        ItemSlot srcSlot = bag[src];
                        string srcCode = CodeOf(srcSlot);
                        var count = new int[1];
                        foreach (object s in ServeBowls(named, what != null, what != null, 1, count)) yield return s;
                        if (count[0] > 0) i = BestFood(st => st != null && st.Block is BlockMeal, true);
                        // What is left in it, said with the meal (16.11 «Проба» e171: a pot of six servings eaten a bowl at a
                        // time read as «ate bowl-…-meal» while the pot «never emptied» — the agent tried eat ×5 and gave up).
                        if (count[0] > 0)
                        {
                            var c = srcSlot.Itemstack?.Collectible as IBlockMealContainer;      // a pot or a crock
                            float left = c == null ? 0 : c.GetQuantityServings(sapi.World, srcSlot.Itemstack);
                            servedFrom = "a portion served from " + srcCode + (left > 0
                                ? " into a bowl: " + Math.Round(left, 2) + " servings still in it (each eat serves one; to cook in it now: stew frees it — the rest into crocks or the cellar)"
                                : " into a bowl: it is empty now (" + CodeOf(srcSlot) + ")");
                        }
                    }
                }
            }
            if (i < 0)
            {
                // A bowl or pot gone to rot feeds nobody (12.10 Добрыня kept three and tried them at every supper).
                int rotten = CountRotten(what == null ? null : Matcher(what));
                throw new TaskFail("I have nothing to eat" + (what != null ? " like " + what : "")
                    + (potWithoutBowl ? "; a cooked pot with a meal is in the bag but I have no empty bowl (bowl-*-fired) to serve it into" : "")
                    + (rotten > 0 ? "; " + rotten + " rotten (Rotten Food: rinse empties them in water)" : "") + " (" + CarriedText() + ")");
            }
            // A single piece is eaten whole and what does not fit is lost (the game caps saturation): not half of it.
            float v = FoodValue(FoodSlot(i)), lost;
            FoodWorth(FoodSlot(i), v, out lost);
            if (lost > 0.5f * v)
                throw new TaskFail("I am nearly full (" + (int)h.Saturation + "/" + (int)h.MaxSaturation + "): " + CodeOf(FoodSlot(i))
                    + " gives " + (int)v + ", " + (int)lost + " of it would be lost; later");
            string code = CodeOf(FoodSlot(i));
            if (!StartEating(i)) throw new TaskFail("I am eating already");
            while (eatUntil > 0) yield return null;
            job.Status = "ate " + code + (h != null ? "; saturation " + (int)h.Saturation + "/" + (int)h.MaxSaturation : "")
                + (servedFrom != null ? "; " + servedFrom : "") + "; " + CarriedText();
        }

        // ---- death and coming back ----

        /// <summary>
        /// Back to life after a death, where a player comes back: the bot's own spawn point (a temporal gear) while it
        /// has uses left, else around the world spawn (the server's spawnRadius), on dry ground nobody claims.
        /// </summary>
        void Respawn()
        {
            if (bot == null || bot.Alive || def.Dead) return;      // dead for good (Permadeath.cs): only the admin's revive
            if (RespawnHeld()) return;      // the death screen: a storm waited out after the spawn was held (SpawnCamp.cs)
            Vec3d to = null;
            ITreeAttribute sp = bot.Attributes.GetTreeAttribute("claudebotSpawn");
            if (sp != null)
            {
                to = SpawnCell(sp);         // off a fire built on it (Stuck.cs)
                int uses = sp.GetInt("uses", -1);
                if (uses > 0)
                {
                    uses--;
                    if (uses == 0) bot.Attributes.RemoveAttribute("claudebotSpawn");
                    else sp.SetInt("uses", uses);
                }
            }
            if (to == null)
            {
                EntityPos ds = sapi.World.DefaultSpawnPosition;
                int radius = Math.Max(0, sapi.World.Config.GetAsInt("spawnRadius", 0));
                Vec3d c = ds == null ? new Vec3d(sapi.WorldManager.MapSizeX / 2.0, 0, sapi.WorldManager.MapSizeZ / 2.0) : ds.XYZ;
                for (int tries = 0; tries < 20 && to == null; tries++)
                {
                    double r = Math.Sqrt(sapi.World.Rand.NextDouble()) * radius, a = sapi.World.Rand.NextDouble() * Math.PI * 2;
                    int x = (int)(c.X + Math.Cos(a) * r), z = (int)(c.Z + Math.Sin(a) * r);
                    if (LoadArea(x - 16, z - 16, x + 16, z + 16) > 0) continue;            // not loaded yet: another try
                    int y = sapi.WorldManager.GetSurfacePosY(x, z) ?? 0;
                    if (y <= 0) continue;
                    var p = new BlockPos(x, y + 1, z, 0);
                    IBlockAccessor ba = sapi.World.BlockAccessor;
                    if (ba.GetBlock(p, BlockLayersAccess.Fluid).Id != 0 || ba.GetBlock(p.UpCopy(), BlockLayersAccess.Fluid).Id != 0) continue;
                    if (!Standable(p)) continue;
                    LandClaim[] claims = sapi.World.Claims.Get(p);
                    if (claims != null && claims.Length > 0) continue;
                    to = new Vec3d(x + 0.5, y + 1, z + 0.5);
                }
                if (to == null)
                {
                    // Nothing loaded fits yet: the spawn itself, once its ground is loaded.
                    if (LoadArea((int)c.X - 16, (int)c.Z - 16, (int)c.X + 16, (int)c.Z + 16) > 0)
                    {
                        sapi.Event.RegisterCallback(dt => Respawn(), 2000);
                        return;
                    }
                    to = new Vec3d(c.X, (sapi.WorldManager.GetSurfacePosY((int)c.X, (int)c.Z) ?? (int)c.Y) + 1, c.Z);
                }
            }
            int bx = (int)Math.Floor(to.X), bz = (int)Math.Floor(to.Z);
            if (LoadArea(bx - 32, bz - 32, bx + 32, bz + 32) > 0)
            {
                sapi.Event.RegisterCallback(dt => Respawn(), 2000);
                return;
            }
            Vec3d at = to;
            OwnJump();
            bot.TeleportToDouble(at.X, at.Y, at.Z, () =>
            {
                if (bot == null) return;
                bot.Revive();
                bot.AnimManager.StopAnimation("die");
                NoteRevived(at);
                Emit(Ev("bot", "msg", "the bot came back to life at " + P(at)));
            });
        }

        /// <summary>
        /// spawnpoint: a temporal gear from the bag sets where the bot comes back after a death (as a player's does,
        /// held to the ground for a few seconds); uses as the server allows (temporalGearRespawnUses).
        /// </summary>
        /// <summary>
        /// spawnpoint x= z= [y=]: the admin (Claude Code, the panel, a village's routine — not the bot's own agent) sets
        /// where the bot comes back after a death, at once and without a gear: a villager by its village, a neighbour
        /// at the player's base by its home there, not at the world spawn far away. The work the bot does goes on.
        /// </summary>
        string SetSpawnPoint(JObject o, string orderId)
        {
            NeedBot();
            if ((orderId ?? "").StartsWith("a", StringComparison.Ordinal)) throw new TaskFail("only the admin sets a spawn point outright; a bot needs a temporal gear");
            int sx = (int)Math.Floor((double)o["x"]), sz = (int)Math.Floor((double)o["z"]);
            int? sy = o["y"] != null ? (int)Math.Floor((double)o["y"]) : sapi.WorldManager.GetSurfacePosY(sx, sz) + 1;
            if (sy == null || sy <= 1) throw new TaskFail("the ground there is not loaded: give y=");
            var ta = new TreeAttribute();
            ta.SetInt("x", sx);
            ta.SetInt("y", sy.Value);
            ta.SetInt("z", sz);
            ta.SetInt("uses", -1);
            bot.Attributes["claudebotSpawn"] = ta;
            MarkBotChunkModified();
            return "after a death I come back at " + sx + " " + sy.Value + " " + sz + " (set by the admin)";
        }

        IEnumerable<object> SpawnPointSkill(JObject o)
        {
            if (o["x"] != null && o["z"] != null)
            {
                job.Status = SetSpawnPoint(o, (string)o["id"]);
                yield break;
            }
            int uses = sapi.World.Config.GetInt("temporalGearRespawnUses", -1);
            if (uses == 0) throw new TaskFail("this server does not let temporal gears set a spawn point");
            System.Func<ItemStack, bool> gear = st => st != null && st.Collectible.Code.Path == "gear-temporal";
            if (!Equip(gear)) throw new TaskFail("I have no temporal gear");
            BlockPos feet = bot.ServerPos.AsBlockPos;
            if (sapi.World.BlockAccessor.GetBlock(feet.DownCopy()) is BlockStaticTranslocator) throw new TaskFail("not on a translocator");
            bot.ServerPos.Pitch = 0;
            PlayAnim("interactstatic");
            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/effect/gears"), bot, null, true, 16f);
            var dust = new SimpleParticleProperties(1, 2, ColorUtil.ToRgba(150, 120, 180, 120), new Vec3d(), new Vec3d(), new Vec3f(-0.1f, 0, -0.1f), new Vec3f(0.1f, 0.2f, 0.1f), 1.5f, 0, 0.2f, 0.2f, EnumParticleModel.Quad);
            for (int t = 0; t < 14; t++)
            {
                dust.MinPos = new Vec3d(feet.X + 0.2, feet.Y + 0.05, feet.Z + 0.2);
                dust.AddPos = new Vec3d(0.6, 0.1, 0.6);
                sapi.World.SpawnParticles(dust);
                yield return 0.25;
            }
            StopAnim("interactstatic");
            ItemSlot hand = bot.RightHandItemSlot;
            if (hand.Empty || !gear(hand.Itemstack)) throw new TaskFail("the gear left my hand");
            hand.TakeOut(1);
            hand.MarkDirty();
            SyncGear();
            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/effect/portal"), bot, null, true, 16f);
            var t2 = new TreeAttribute();
            t2.SetInt("x", feet.X);
            t2.SetInt("y", feet.Y);
            t2.SetInt("z", feet.Z);
            t2.SetInt("uses", uses);
            bot.Attributes["claudebotSpawn"] = t2;
            MarkBotChunkModified();
            job.Status = "after a death I come back here: " + P(feet) + (uses > 0 ? " (" + uses + " times)" : "");
        }
    }
}
