using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // A seller publishes its own normal trade offer. A buyer accepts exactly
        // that revision, nearby, for actual rusty gears. No prices or speech here.
        string BuyFromBot(JObject o)
        {
            NeedBot();
            string player = (string)o["player"];
            var seller = BotOf(Someone(player));
            if (seller == null || seller == this || seller.bot == null || seller.bag == null)
                throw new TaskFail("a different living NPC seller is required");
            if (bot.ServerPos.DistanceTo(seller.bot.ServerPos.XYZ) > 4)
                throw new TaskFail("come within 4 m of the seller first");
            if ((job != null && job.Verb != "rest" && job.Verb != "wait") ||
                (seller.job != null && seller.job.Verb != "rest" && seller.job.Verb != "wait"))
                throw new TaskFail("finish the current work before trading");
            string id = (string)o["item"], quote = (string)o["quote"];
            JObject offer = null;
            foreach (JObject candidate in seller.offers)
                if ((string)candidate["id"] == id && (string)candidate["quote"] == quote && !string.IsNullOrEmpty(quote))
                    offer = candidate;
            if (offer == null) throw new TaskFail("that offer revision is no longer available; ask the seller again");
            if (offer["buyer"] != null && !string.Equals((string)offer["buyer"], botName, StringComparison.OrdinalIgnoreCase))
                throw new TaskFail("this parcel is reserved for another buyer");
            if (offer["task"] != null) throw new TaskFail("NPC market supports carried goods; finish manufacture before offering them");
            var price = offer["price"] as JArray;
            var goods = offer["give"] as JObject;
            if (price == null || price.Count != 1 || goods == null)
                throw new TaskFail("NPC market price must be one quantity of rusty gears");
            string money = ((string)price[0]["what"] ?? "").TrimStart('=');
            if (money != "gear-rusty") throw new TaskFail("trade between settlements uses gear-rusty only");
            int cost = (int?)price[0]["n"] ?? 0, count = (int?)goods["n"] ?? 0;
            string code = ((string)goods["what"] ?? "").TrimStart('=');
            if (!MarketCode(code) || code == "gear-rusty" ||
                cost < 1 || cost > 256 || count < 1 || count > 4096)
                throw new TaskFail("offer needs an exact item code and bounded positive quantities");

            // Stage the complete exchange on cloned bags. Failure at ANY point
            // leaves both real inventories and the published offer untouched.
            var buyerStage = MarketCopy(bag);
            var sellerStage = MarketCopy(seller.bag);
            var payment = MarketTake(buyerStage, money, cost);
            var parcel = MarketTake(sellerStage, code, count);
            MarketPut(buyerStage, parcel);
            MarketPut(sellerStage, payment);
            var buyerBefore = MarketCopy(bag);
            var sellerBefore = MarketCopy(seller.bag);
            try
            {
                MarketApply(buyerStage, bag);
                MarketApply(sellerStage, seller.bag);
                SaveBag();
                seller.SaveBag();
            }
            catch
            {
                MarketApply(buyerBefore, bag);
                MarketApply(sellerBefore, seller.bag);
                SaveBag();
                seller.SaveBag();
                throw;
            }
            seller.offers.Remove(offer);        // one offer, one complete exchange
            seller.SaveMemory();
            SaveMemory();
            MarketEvent("bought", seller, quote, code, count, cost, (string)offer["contract"]);
            seller.MarketEvent("sold", this, quote, code, count, cost, (string)offer["contract"]);
            return "bought " + count + " " + code + " from " + seller.botName + " for " + cost + " gear-rusty; quote " + quote;
        }

        static bool MarketCode(string code)
        {
            if (string.IsNullOrEmpty(code) || code[0] == '-' || code[code.Length - 1] == '-') return false;
            foreach (char c in code) if (!(c >= 'a' && c <= 'z') && !(c >= '0' && c <= '9') && c != '-') return false;
            return true;
        }

        InventoryGeneric MarketCopy(InventoryGeneric source)
        {
            var copy = new InventoryGeneric(source.Count, "claudebot-market", Guid.NewGuid().ToString("N"), sapi);
            for (int i = 0; i < source.Count; i++) copy[i].Itemstack = source[i].Itemstack?.Clone();
            return copy;
        }

        static bool MarketMatches(ItemStack stack, string code) =>
            stack != null && stack.Collectible.Code.Domain == "game" && stack.Collectible.Code.Path == code;

        List<ItemStack> MarketTake(InventoryGeneric source, string code, int count)
        {
            int have = 0;
            for (int i = 0; i < source.Count; i++)
                if (MarketMatches(source[i].Itemstack, code)) have += source[i].Itemstack.StackSize;
            if (have < count) throw new TaskFail("not enough " + code + ": have " + have + ", need " + count);
            var result = new List<ItemStack>();
            for (int i = 0; i < source.Count && count > 0; i++)
            {
                if (!MarketMatches(source[i].Itemstack, code)) continue;
                var stack = source[i].TakeOut(Math.Min(count, source[i].Itemstack.StackSize));
                count -= stack.StackSize;
                result.Add(stack);
            }
            return result;
        }

        void MarketPut(InventoryGeneric destination, List<ItemStack> stacks)
        {
            foreach (var stack in stacks)
            {
                var from = new DummySlot(stack);
                for (int pass = 0; pass < 2; pass++)
                    for (int i = 0; i < destination.Count && !from.Empty; i++)
                    {
                        if (destination[i].Empty != (pass == 1)) continue;
                        from.TryPutInto(sapi.World, destination[i], Math.Min(from.StackSize, Math.Max(1, from.Itemstack.Collectible.MaxStackSize)));
                    }
                if (!from.Empty) throw new TaskFail("the complete exchange does not fit in the bags; nothing was transferred");
            }
        }

        static void MarketApply(InventoryGeneric source, InventoryGeneric destination)
        {
            for (int i = 0; i < destination.Count; i++)
            {
                destination[i].Itemstack = source[i].Itemstack?.Clone();
                destination[i].MarkDirty();
            }
        }

        void MarketEvent(string state, ClaudeBotSystem other, string quote, string code, int count, int cost, string contract)
        {
            var e = Ev("deal");
            e["state"] = state;
            e["peer"] = other.botName;
            e["peerBot"] = other.def.Id;
            e["quote"] = quote;
            e["what"] = code;
            e["n"] = count;
            e["currency"] = "gear-rusty";
            e["paid"] = cost;
            if (contract != null) e["contract"] = contract;
            Emit(e);
        }
    }
}
