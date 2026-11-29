using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Calcining like a player (14.11 «Проба» валундрагм: the elder asked Ярополк to «обжечь кремень» for fire clay; he gathered
    /// 64 flint and said he did not know how): a thing the firepit turns into something else by itself, too hot for firewood
    /// and not food — flint into calcined flint at 1000 °C, crushed limestone into quicklime at 825 °C — into the firepit's
    /// input slot as it is (no crucible), charcoal or hotter in the fuel slot (firewood burns at 700 °C), the fire kept hot
    /// (TendFire, as a smelt keeps it) till the input has all turned, the result taken out of the output slot. It is the
    /// order `roast what==flint`: the same fire, the same slot, the heat is what differs.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>Something a hot fire turns into something else by itself: combustibleProps with a smeltedStack, no
        /// crucible, above a cook's heat (Roastable below 400 °C), not fired in a kiln (smelting type Fire: clay), an item, not
        /// food when done.</summary>
        internal static bool Calcinable(ItemStack st)
        {
            CombustibleProperties cp = st?.Collectible?.CombustibleProps;
            if (cp == null || cp.SmeltedStack == null || cp.RequiresContainer || cp.MeltingPoint < 400 || cp.SmeltingType == EnumSmeltType.Fire) return false;
            if (!(st.Collectible is Item)) return false;
            return cp.SmeltedStack.ResolvedItemstack?.Collectible?.NutritionProps == null;
        }

        /// <summary>Charcoal for a fire that calcines n pieces: 3 to bring the fire up and one more for every 2 pieces (a
        /// piece of charcoal burns 40 s; flint turns at 1000 °C in 13 s). The planner's need is the same (WorkRecipeCatalog).</summary>
        internal static int CalcineFuel(int pieces) => (Math.Max(1, pieces) + 1) / 2 + 3;

        /// <summary>A roast order that names something to calcine (in the bag or hands, or the game's item by its exact
        /// code), not food.</summary>
        bool CalcineWanted(string what)
        {
            if (string.IsNullOrEmpty(what)) return false;
            System.Func<ItemStack, bool> named = Matcher(what);
            if (CarriedFirst(st => named(st) && Calcinable(st)) != null) return true;
            if (CarriedFirst(st => named(st) && Roastable(st)) != null) return false;
            string code = what.TrimStart('=').ToLowerInvariant();
            if (code.IndexOf('|') >= 0 || code.IndexOf('*') >= 0) return false;
            Item item = sapi.World.GetItem(new AssetLocation(code.Contains(":") ? code : "game:" + code));
            return item != null && Calcinable(new ItemStack(item));
        }

        /// <summary>Why a firepit will not calcine `code` at `need` °C, or null: something else in its input (food, a crucible,
        /// another thing), or a fire burning fuel too cool.</summary>
        string CalcineFireUnfit(BlockEntityFirepit f, string code, float need)
        {
            if (f == null) return "is gone";
            ItemStack input = f.Inventory[1].Itemstack;
            if (input != null && CodeOf(input) != code && !IsRot(input)) return "holds " + CodeOf(input);
            ItemStack fuel = f.Inventory[0].Itemstack;
            if (f.IsBurning && fuel != null && (fuel.Collectible.CombustibleProps?.BurnTemperature ?? 0) < need)
                return "burns " + CodeOf(fuel) + ", too cool";
            return null;
        }

        IEnumerable<object> CalcineSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string what = (string)o["what"] ?? (string)o["text"];
            System.Func<ItemStack, bool> named = Matcher(what);
            System.Func<ItemStack, bool> match = st => named(st) && Calcinable(st);
            ItemStack sample = CarriedFirst(match);
            if (sample == null)
            {
                Item item = sapi.World.GetItem(new AssetLocation(what.TrimStart('=').Contains(":") ? what.TrimStart('=') : "game:" + what.TrimStart('=')));
                if (item != null) sample = new ItemStack(item);
            }
            if (sample == null || !Calcinable(sample)) throw new TaskFail("nothing to calcine: " + what + " is not something a hot fire turns by itself");
            string code = CodeOf(sample);
            CombustibleProperties cp = sample.Collectible.CombustibleProps;
            string madeCode = CodeOf(cp.SmeltedStack.ResolvedItemstack);
            System.Func<ItemStack, bool> same = st => st != null && CodeOf(st) == code;
            int ratio = Math.Max(1, cp.SmeltedRatio);
            int n = (int?)o["n"] ?? Math.Max(1, CountCarried(same));
            n = Math.Max(ratio, Math.Min(64, n));
            n -= n % ratio;
            float need = cp.MeltingPoint + 20;
            System.Func<ItemStack, bool> hotFuel = st => st != null && st.Collectible.CombustibleProps != null && st.Collectible.CombustibleProps.BurnTemperature >= need
                && st.Collectible.CombustibleProps.BurnDuration > 0 && !(st.Collectible is BlockCookingContainer) && !(st.Collectible is BlockSmeltingContainer)
                && !Calcinable(st);
            string fuelWord = "fuel hot enough for " + (int)cp.MeltingPoint + " °C (brown coal ore-lignite 1100 °C, black coal, anthracite, charcoal or coke; firewood burns at 700 °C)";

            // A fire: one that holds this already (an earlier try), else a free one; too cool or taken — another near, or my own.
            var at = new BlockPos[1];
            foreach (object s in UseFirepit(o, at, f => CalcineFireUnfit(f, code, need) == null)) yield return s;
            BlockPos fp = at[0];
            var be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            string unfit = CalcineFireUnfit(be, code, need), elsewhere = "";
            if (unfit != null)
            {
                var other = new BlockPos[1];
                var why = new string[1];
                foreach (object s in SmeltFireElsewhere(o, fp, need, other, why)) yield return s;
                if (other[0] != null)
                {
                    Progress("the fire at " + P(fp) + " " + unfit + (unfit.EndsWith("too cool") ? " for " + code : "") + ": calcining at the firepit at " + P(other[0]));
                    fp = other[0];
                    be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                    o["firepit"] = new JArray(fp.X, fp.Y, fp.Z);
                }
                else elsewhere = "; no other firepit near is free, and none of my own: " + why[0];
            }
            if (be == null) throw new TaskFail("the firepit is gone");
            int already = same(be.Inventory[1].Itemstack) ? be.Inventory[1].StackSize : 0;
            int toPut = Math.Max(0, n - already);

            // Supplies: the pieces and the fuel (what already lies in the fire counts).
            if (toPut > 0) foreach (object s in Gather(what + " (something a hot fire calcines)", match, toPut)) yield return s;
            int fuelCount = CalcineFuel(n);
            int inFire = !be.Inventory[0].Empty && hotFuel(be.Inventory[0].Itemstack) ? be.Inventory[0].StackSize : 0;
            int toBring = Math.Max(0, fuelCount - inFire);
            // Mined coal first (brown coal lies in the stores by the stack; charcoal is the smith's), then any hot fuel.
            System.Func<ItemStack, bool> minedCoal = st => hotFuel(st) && st.Collectible.Code.Path.StartsWith("ore-", StringComparison.Ordinal);
            if (toBring > 0 && CountCarried(hotFuel) < toBring)
                foreach (object s in Gather(fuelWord, minedCoal, toBring - (CountCarried(hotFuel) - CountCarried(minedCoal)), false)) yield return s;
            if (toBring > 0) foreach (object s in Gather(fuelWord, hotFuel, toBring)) yield return s;

            foreach (object s in ReachFor(fp)) yield return s;
            be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("the firepit is gone");
            var got = new Dictionary<string, int>();
            ClearRot(be, fp);
            unfit = CalcineFireUnfit(be, code, need);
            if (unfit != null) throw new TaskFail("the firepit at " + P(fp) + " " + unfit + (unfit.EndsWith("too cool") ? " for " + code + ": let it burn down or use another firepit" : "") + elsewhere);
            EmptyOutput(be, got);
            // Fuel of the right heat: cool fuel in the slot has to come out first (a slot holds one kind).
            if (!be.Inventory[0].Empty && !hotFuel(be.Inventory[0].Itemstack))
            {
                ItemStack old = be.Inventory[0].TakeOutWhole();
                ItemStack rest = PutInBag(old);
                if (rest != null) sapi.World.SpawnItemEntity(rest, new Vec3d(fp.X + 0.5, fp.Y + 0.6, fp.Z + 0.5));
                be.Inventory[0].MarkDirty();
            }
            // The fuel slot holds one kind (brown coal and charcoal both carried, 14.11: валундрагм's stores hold
            // brown coal): only what joins the slot goes in, any hot kind once it is empty.
            System.Func<ItemStack, bool> joins = st =>
            {
                if (!hotFuel(st)) return false;
                var f = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                ItemStack inSlot = f?.Inventory[0].Itemstack;
                return inSlot == null || CodeOf(inSlot) == CodeOf(st);
            };
            // and mined coal before the charcoal carried, which stays for the smith
            System.Func<ItemStack, bool> feedable = st => joins(st) && (minedCoal(st) || BagFind(x => joins(x) && minedCoal(x)) < 0);
            var fed = new int[1];
            int fi = BagFind(feedable);
            if (fi >= 0 && be.Inventory[0].StackSize < 2)
            {
                fed[0] += bag[fi].TryPutInto(sapi.World, be.Inventory[0], 2 - be.Inventory[0].StackSize);
                bag[fi].MarkDirty();
            }
            if (be.Inventory[0].Empty) throw new TaskFail("no " + fuelWord + " in my bag or the chests within 16 m");
            SaveBag();
            be.MarkDirty(true);

            // Into the input slot, as with shift + right click: the fire turns them one at a time.
            FaceTowards(new Vec3d(fp.X + 0.5, fp.Y + 0.3, fp.Z + 0.5));
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            int put = 0;
            for (int i = 0; i < bag.Count && put < toPut; i++)
            {
                if (bag[i].Empty || !same(bag[i].Itemstack)) continue;
                put += bag[i].TryPutInto(sapi.World, be.Inventory[1], toPut - put);
                bag[i].MarkDirty();
            }
            foreach (ItemSlot hand in new[] { bot.LeftHandItemSlot, bot.RightHandItemSlot })
            {
                if (put >= toPut || hand.Empty || !same(hand.Itemstack)) continue;
                put += hand.TryPutInto(sapi.World, be.Inventory[1], toPut - put);
                hand.MarkDirty();
            }
            SaveBag();
            SyncGear();
            be.MarkDirty(true);
            if (be.Inventory[1].Empty) throw new TaskFail("the firepit took none of the " + code + " (" + CarriedText() + ")");
            workplaceUntouched = false;     // from here the fire holds this bot's work (Workplaces.cs)
            int pieces = be.Inventory[1].StackSize;
            Progress((already > 0 ? already + " " + code + " were in the fire already; " : "") + "calcining " + pieces + " " + code + " into " + madeCode
                + " on the fire at " + P(fp) + " (needs " + (int)cp.MeltingPoint + " °C)");
            foreach (object s in LightFirepit(fp)) yield return s;

            // Kept hot till all has turned: two pieces of fuel in the slot, lit again if it goes out (TendFire).
            double start = Seconds, until = Seconds + Math.Min(900, 120 + pieces * Math.Max(15, cp.MeltingDuration * 2) / ratio);
            double told = Seconds;
            while (Seconds < until)
            {
                yield return 2.0;
                be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
                if (be == null) throw new TaskFail("the firepit is gone");
                if (be.Inventory[1].Empty || be.Inventory[1].StackSize < ratio || !same(be.Inventory[1].Itemstack)) break;
                if (BagFind(hotFuel) < 0 && be.Inventory[0].Empty && !be.IsBurning)
                    throw new TaskFail("ran out of " + fuelWord + ": " + be.Inventory[1].StackSize + " " + code + " still in the fire at " + P(fp));
                foreach (object s in TendFire(fp, feedable, fed)) yield return s;
                if (Seconds - told > 30)
                {
                    told = Seconds;
                    float t = 0;
                    try { t = be.InputStackTemp; } catch (Exception) { }
                    Progress(be.Inventory[1].StackSize + " " + code + " in the fire at " + (int)t + " °C (turns at " + (int)cp.MeltingPoint + "), "
                        + be.Inventory[2].StackSize + " " + madeCode + " done");
                }
            }
            be = ba.GetBlockEntity(fp) as BlockEntityFirepit;
            if (be == null) throw new TaskFail("the firepit is gone");
            EmptyOutput(be, got);
            // The fuel put in and not burnt: back into the bag (only the piece already burning is lost); never more than put in.
            ItemSlot fuelSlot = be.Inventory[0];
            int back = Math.Min(fed[0], fuelSlot.StackSize);
            if (back > 0 && hotFuel(fuelSlot.Itemstack))
            {
                ItemStack left = fuelSlot.TakeOut(back);
                ItemStack rest = PutInBag(left);
                if (rest != null && rest.StackSize > 0)
                {
                    if (fuelSlot.Empty) fuelSlot.Itemstack = rest;
                    else fuelSlot.Itemstack.StackSize += rest.StackSize;
                }
                fuelSlot.MarkDirty();
            }
            be.MarkDirty(true);
            SaveBag();
            SyncGear();
            string stays = be.Inventory[1].Empty ? "" : "; " + be.Inventory[1].StackSize + " " + code + " still in the fire (it went out or took too long: roast what==" + code + " again)";
            job.Status = "calcined " + (got.Count == 0 ? "nothing" : Summary(got)) + " at " + P(fp) + " in " + (int)(Seconds - start) + " s" + stays + "; " + CarriedText();
            if (got.Count == 0 && stays.Length > 0) throw new TaskFail(job.Status);
        }
    }
}
