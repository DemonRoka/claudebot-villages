using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The game's own traders (EntityTradingHumanoid: the wandering and village traders), as a player trades with them:
    /// walk up, look at what they sell and buy, sell for rusty gears and buy with them (e5, 12.10: «нпс должны
    /// уметь торговать с торговцами, которые уже есть в игре, зарабатывая шестерёнки»). The game's own exchange
    /// (InventoryTrader.TryBuySell) wants an IPlayer; this one keeps its rules on the bot's bag: whole lots, the trader's
    /// prices, stock (what it sells) and demand (what it still buys), its gears, freshness, and the same bookkeeping
    /// afterwards (stock down, gears in the trader's money slot, saved with its entity, an audit line).
    /// Orders: `traders [r=64] [what=]` — at once; `barter [trader=id] [sell=code:n,…] [buy=code:n,…]` — a job.
    /// Traders seen are remembered for all bots (save game data "claudebot-traders"): a far one is walked to.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const string TradersKey = "claudebot-traders";
        const string Gear = "gear-rusty";
        static JObject knownTraders;            // entity id -> {name, kind, pos, money, sells, buys, seen (game days)}
        static ICoreAPI knownTradersApi;

        JObject KnownTraders()
        {
            if (knownTraders == null || knownTradersApi != sapi)
            {
                knownTradersApi = sapi;
                knownTraders = new JObject();
                try
                {
                    byte[] data = sapi.WorldManager.SaveGame.GetData(TradersKey);
                    if (data != null) knownTraders = JObject.Parse(Encoding.UTF8.GetString(data));
                }
                catch (Exception e) { Log("known traders unreadable, starting anew: " + e.Message); }
            }
            return knownTraders;
        }

        void SaveKnownTraders()
        {
            sapi.WorldManager.SaveGame.StoreData(TradersKey, Encoding.UTF8.GetBytes(KnownTraders().ToString(Formatting.None)));
            WriteTradersFile();
        }

        static bool tradersFileWritten;

        /// <summary>
        /// The remembered traders for the residents' code too (claudebots/traders.json, the same snapshot: name, kind, pos,
        /// money, sells/buys lots, seen): a village short of food buys some where one of its people saw a food trader
        /// (foodtrade.py, 03.11 «голод как у игрока» п. 9).
        /// </summary>
        void WriteTradersFile()
        {
            try
            {
                string dir = System.IO.Path.Combine(Vintagestory.API.Config.GamePaths.DataPath, "claudebots");
                if (!System.IO.Directory.Exists(dir)) return;
                string path = System.IO.Path.Combine(dir, "traders.json");
                System.IO.File.WriteAllText(path + ".tmp", KnownTraders().ToString(Formatting.None));
                System.IO.File.Move(path + ".tmp", path, true);
                tradersFileWritten = true;
            }
            catch (Exception e) { Log("traders.json: " + e.Message); }
        }

        double tradersLookAt;

        /// <summary>
        /// Every 10 s: a trader within 16 m is seen in passing, as a player sees the wagon and its goods when going by — new
        /// to the village's memory or not looked at for a quarter of a day, its goods remembered (no `traders` asked).
        /// </summary>
        void TradersTick()
        {
            if (bot == null || !bot.Alive || Seconds < tradersLookAt) return;
            tradersLookAt = Seconds + 10;
            if (!tradersFileWritten && KnownTraders().Count > 0) WriteTradersFile();
            EntityTradingHumanoid[] near = TradersAround(bot.ServerPos.XYZ, 16);
            if (near.Length == 0) return;
            double now = sapi.World.Calendar.TotalDays;
            foreach (var t in near)
            {
                var mem = KnownTraders()[t.EntityId.ToString()] as JObject;
                if (mem == null || now - ((double?)mem["seen"] ?? 0) > 0.25)
                {
                    SeeTraders(near);
                    return;
                }
            }
        }

        static readonly Dictionary<string, string> TraderKinds = new Dictionary<string, string>
        {
            ["agriculture"] = "земледелие", ["artisan"] = "ремесленник", ["buildmaterials"] = "стройматериалы",
            ["clothing"] = "одежда", ["commodities"] = "сырьё", ["furniture"] = "мебель", ["luxuries"] = "роскошь",
            ["survivalgoods"] = "припасы", ["treasurehunter"] = "кладоискатель",
        };

        static string TraderKind(Entity t)
        {
            // trader-male-commodities-temperate; a village's villager-… keeps its own name
            string[] parts = t.Code.Path.Split('-');
            if (parts.Length >= 3 && parts[0] == "trader")
            {
                string ru;
                return TraderKinds.TryGetValue(parts[2], out ru) ? ru : parts[2];
            }
            return t.Code.Path;
        }

        static string TraderName(Entity t)
        {
            string name = t.GetBehavior<EntityBehaviorNameTag>()?.DisplayName;
            return string.IsNullOrWhiteSpace(name) ? "торговец" : name;
        }

        static string ShortCode(ItemStack st) =>
            st.Collectible.Code.Domain == "game" ? st.Collectible.Code.Path : st.Collectible.Code.ToShortString();

        // A trade slot with a lot in it. The slot's own stack is the one to read: the TradeItem's copy comes back from the
        // save unresolved (no Collectible) — the game itself takes the slot's (InventoryTrader.AddToBuyingCart).
        static bool TradeSlot(ItemSlotTrade s) =>
            s != null && !s.Empty && s.Itemstack.Collectible != null && s.TradeItem?.Stack != null;

        static JObject TradeLot(ItemSlotTrade s)
        {
            var ti = s.TradeItem;
            return new JObject
            {
                ["what"] = ShortCode(s.Itemstack), ["name"] = s.Itemstack.GetName(), ["lot"] = ti.Stack.StackSize,
                ["price"] = ti.Price, ["stock"] = ti.Stock,
            };
        }

        JObject TraderSnapshot(EntityTradingHumanoid t)
        {
            var sells = new JArray();
            var buys = new JArray();
            var inv = t.Inventory;
            if (inv != null)
            {
                foreach (var s in inv.SellingSlots) if (TradeSlot(s)) sells.Add(TradeLot(s));
                foreach (var s in inv.BuyingSlots) if (TradeSlot(s)) buys.Add(TradeLot(s));
            }
            var p = t.ServerPos;
            return new JObject
            {
                ["name"] = TraderName(t), ["kind"] = TraderKind(t), ["code"] = t.Code.Path,
                ["pos"] = new JArray(Math.Round(p.X, 1), Math.Round(p.Y, 1), Math.Round(p.Z, 1)),
                ["money"] = inv == null ? 0 : inv.GetTraderAssets(), ["sells"] = sells, ["buys"] = buys,
                ["seen"] = Math.Round(sapi.World.Calendar.TotalDays, 2),
            };
        }

        EntityTradingHumanoid[] TradersAround(Vec3d at, double r)
        {
            Entity[] found = sapi.World.GetEntitiesAround(at, (float)r, (float)Math.Max(8, r / 2), e => e is EntityTradingHumanoid && e.Alive);
            var list = new List<EntityTradingHumanoid>();
            foreach (Entity e in found) list.Add((EntityTradingHumanoid)e);
            list.Sort((a, b) => a.ServerPos.DistanceTo(at).CompareTo(b.ServerPos.DistanceTo(at)));
            return list.ToArray();
        }

        /// <summary>Sees the traders around (as a player who walks up and opens the trade window) and remembers them.</summary>
        void SeeTraders(EntityTradingHumanoid[] seen)
        {
            if (seen.Length == 0) return;
            JObject known = KnownTraders();
            foreach (var t in seen) known[t.EntityId.ToString()] = TraderSnapshot(t);
            SaveKnownTraders();
        }

        static string LotText(JToken lot) =>
            (int)lot["lot"] + " " + (string)lot["what"] + " за " + (int)lot["price"] + " (" +
            ((int)lot["stock"] > 0 ? "ещё " + (int)lot["stock"] + " партий" : "нет") + ")";

        string TraderText(string id, JObject t, Vec3d from, string what)
        {
            var pos = (JArray)t["pos"];
            var at = new Vec3d((double)pos[0], (double)pos[1], (double)pos[2]);
            var sb = new StringBuilder();
            sb.Append("торговец ").Append(id).Append(" «").Append((string)t["name"]).Append("» (").Append((string)t["kind"]).Append(") у ")
              .Append(P(at)).Append(", ").Append(N(from.DistanceTo(at))).Append(" м; у него шестерёнок ").Append((int)t["money"]);
            double age = sapi.World.Calendar.TotalDays - ((double?)t["seen"] ?? 0);
            if (age > 0.05) sb.Append("; видели ").Append(N(age)).Append(" дн. назад");
            foreach (string side in new[] { "sells", "buys" })
            {
                var lots = new List<string>();
                foreach (JToken lot in (JArray)t[side])
                    if (string.IsNullOrEmpty(what) || ((string)lot["what"]).Contains(what) || ((string)lot["name"] ?? "").ToLowerInvariant().Contains(what))
                        lots.Add(LotText(lot));
                sb.Append(side == "sells" ? "; продаёт: " : "; покупает: ").Append(lots.Count == 0 ? "—" : string.Join(", ", lots));
            }
            return sb.ToString();
        }

        int GearsIn(InventoryGeneric inv)
        {
            int n = 0;
            for (int i = 0; i < inv.Count; i++) if (MarketMatches(inv[i].Itemstack, Gear)) n += inv[i].Itemstack.StackSize;
            return n;
        }

        /// <summary>Order "traders": the traders in r (default 64) seen now, then the remembered ones; what= filters the goods.</summary>
        string TradersOrder(JObject o)
        {
            NeedBot();
            double r = Math.Max(4, Math.Min(128, (double?)o["r"] ?? 64));
            string what = ((string)o["what"] ?? "").Trim().ToLowerInvariant();
            Vec3d at = bot.ServerPos.XYZ;
            var seen = TradersAround(at, r);
            SeeTraders(seen);
            var near = new HashSet<string>();
            var lines = new List<string>();
            foreach (var t in seen)
            {
                string id = t.EntityId.ToString();
                near.Add(id);
                lines.Add(TraderText(id, (JObject)KnownTraders()[id], at, what));
            }
            var far = new List<KeyValuePair<double, string>>();
            foreach (var kv in KnownTraders())
            {
                if (near.Contains(kv.Key)) continue;
                var pos = (JArray)kv.Value["pos"];
                double d = at.DistanceTo(new Vec3d((double)pos[0], (double)pos[1], (double)pos[2]));
                far.Add(new KeyValuePair<double, string>(d, TraderText(kv.Key, (JObject)kv.Value, at, what) + " (сейчас не вижу — по памяти)"));
            }
            far.Sort((a, b) => a.Key.CompareTo(b.Key));
            for (int i = 0; i < far.Count && i < 6; i++) lines.Add(far[i].Value);
            string head = "у меня " + GearsIn(bag) + " " + Gear + ". ";
            if (lines.Count == 0)
                return head + "торговцев в " + N(r) + " м не видно и прежде не встречал. Торговцы живут в своих лавках-повозках и в деревнях: " +
                       "найди их разведкой, подойди и снова traders.";
            return head + string.Join(" | ", lines) + ". Цена — за партию (lot штук); продать/купить: barter trader=ID sell=код:штук buy=код:штук";
        }

        static List<KeyValuePair<string, int>> BarterList(JToken arg)
        {
            var list = new List<KeyValuePair<string, int>>();
            if (arg == null) return list;
            foreach (string part in ((string)arg).Split(new[] { ',', ';', ' ' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string[] kv = part.Split(':');
                string code = kv[0].Trim().ToLowerInvariant();
                if (code.StartsWith("game:")) code = code.Substring(5);
                int n = -1;                                 // no number or "all": as many as there are
                if (kv.Length > 1 && kv[1] != "all" && (!int.TryParse(kv[1], out n) || n < 1))
                    throw new TaskFail("bad amount in " + part + ": code:n or code:all");
                if (code.Length == 0) throw new TaskFail("bad item in " + part);
                list.Add(new KeyValuePair<string, int>(code, n));
            }
            return list;
        }

        /// <summary>
        /// Job "barter": to the trader (trader=id, a remembered one is walked to; without it the nearest seen), then one
        /// exchange as the trade window's [Buy/sell]: sell= goes first (whole lots, no more than it still buys and can pay
        /// for), buy= (whole lots, rounded up to the lot, no more than its stock) is paid with the gears in the bag and
        /// those just earned. Everything is checked on a copy of the bag: a failure changes nothing.
        /// </summary>
        IEnumerable<object> BarterSkill(JObject o)
        {
            var sells = BarterList(o["sell"]);
            var buys = BarterList(o["buy"]);
            if (sells.Count == 0 && buys.Count == 0) throw new TaskFail("what to trade? sell=code:n,… and/or buy=code:n,… (traders shows the goods)");
            string id = (string)o["trader"];
            EntityTradingHumanoid t = null;
            if (string.IsNullOrEmpty(id))
            {
                var seen = TradersAround(bot.ServerPos.XYZ, 64);
                if (seen.Length == 0) throw new TaskFail("no trader within 64 m; give trader=ID (traders lists the remembered ones)");
                t = seen[0];
                id = t.EntityId.ToString();
            }
            long eid;
            if (!long.TryParse(id, out eid)) throw new TaskFail("trader=ID: the number traders shows");
            t = t ?? sapi.World.GetEntityById(eid) as EntityTradingHumanoid;
            if (t == null)
            {
                // Remembered and far: walk to where it was seen; it shows up once its chunk is loaded around the bot.
                var mem = KnownTraders()[id] as JObject;
                if (mem == null) throw new TaskFail("no trader " + id + " seen or remembered; traders shows them");
                var pos = (JArray)mem["pos"];
                Vec3d there = new Vec3d((double)pos[0], (double)pos[1], (double)pos[2]);
                Progress("to the trader " + (string)mem["name"] + " at " + P(there));
                foreach (object s in RecoverMovement(() => WalkTo(there, 6), "to the trader")) yield return s;
                t = sapi.World.GetEntityById(eid) as EntityTradingHumanoid;
                if (t == null || !t.Alive)
                {
                    var here = TradersAround(bot.ServerPos.XYZ, 24);
                    KnownTraders().Remove(id);      // the bot stands where it was, its chunk is loaded: it is gone
                    SaveKnownTraders();
                    SeeTraders(here);
                    throw new TaskFail("the trader " + (string)mem["name"] + " is no longer at " + P(there) +
                                       (here.Length > 0 ? "; here is trader " + here[0].EntityId + " (traders)" : ""));
                }
            }
            // Up to it, as a player walks up to the trader to open its window (it may walk about its stall).
            for (int tries = 0; tries < 4 && t.Alive && t.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 3.5; tries++)
            {
                Progress("to the trader " + TraderName(t));
                foreach (object s in RecoverMovement(() => WalkTo(t.ServerPos.XYZ, 2.2, 90), "to the trader")) yield return s;
            }
            if (!t.Alive) throw new TaskFail("the trader is gone");
            if (t.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 4.5)
                throw new TaskFail("could not get within 4 m of the trader (" + N(t.ServerPos.DistanceTo(bot.ServerPos.XYZ)) + " m)");
            FaceTowards(t.ServerPos.XYZ.Add(0, t.LocalEyePos.Y, 0));
            // A player at its window first: wait as one waits one's turn.
            for (int w = 0; w < 30 && t.WatchedAttributes.GetString("tradingPlayerUID") != null; w++)
            {
                if (w == 0) Progress("waiting: a player is trading with " + TraderName(t));
                yield return 1.0;
            }
            if (t.WatchedAttributes.GetString("tradingPlayerUID") != null) throw new TaskFail("a player is trading with the trader; try later");
            job.Status = Barter(t, sells, buys);
            yield return 1.0;               // the nod
        }

        string Barter(EntityTradingHumanoid t, List<KeyValuePair<string, int>> sells, List<KeyValuePair<string, int>> buys)
        {
            var inv = t.Inventory;
            if (inv == null) throw new TaskFail("the trader has no goods");
            var stage = MarketCopy(bag);
            var notes = new List<string>();
            var sold = new List<string>();
            var bought = new List<string>();
            var stockUse = new Dictionary<ItemSlotTrade, int>();
            var parcels = new List<ItemStack>();
            int cost = 0, gain = 0, traderMoney = inv.GetTraderAssets();

            // Buying: the lots it sells, rounded up to whole lots, no more than its stock.
            foreach (var want in buys)
            {
                ItemSlotTrade slot = null;
                foreach (var s in inv.SellingSlots)
                    if (TradeSlot(s) && ShortCode(s.Itemstack) == want.Key) slot = s;
                if (slot == null) throw new TaskFail("the trader does not sell " + want.Key + " (traders shows what it sells)");
                var ti = slot.TradeItem;
                int lot = Math.Max(1, ti.Stack.StackSize);
                int lots = want.Value < 0 ? ti.Stock : (want.Value + lot - 1) / lot;
                int used;
                stockUse.TryGetValue(slot, out used);
                if (lots > ti.Stock - used)
                {
                    if (ti.Stock - used <= 0) throw new TaskFail("the trader has no " + want.Key + " left");
                    notes.Add("only " + (ti.Stock - used) + " lots of " + want.Key + " in stock");
                    lots = ti.Stock - used;
                }
                var parcel = slot.Itemstack.Clone();
                parcel.StackSize = lots * lot;
                parcel.ResolveBlockOrItem(sapi.World);
                if (parcel.Collectible is ITradeableCollectible tc)
                {
                    var r = tc.OnTryTrade(t, new DummySlot(parcel.Clone()), EnumTradeDirection.Buy);
                    if (r != EnumTransactionResult.Success) throw new TaskFail("the trader will not sell " + want.Key + ": " + r);
                }
                stockUse[slot] = used + lots;
                cost += lots * ti.Price;
                parcels.Add(parcel);
                bought.Add(lots * lot + " " + want.Key);
            }

            // Selling: whole lots of what it still buys (fresh enough, as the game checks), as many as it can pay for.
            foreach (var offer in sells)
            {
                if (offer.Key == Gear) throw new TaskFail("gears are the money, not goods");
                ItemSlotTrade cond = null;
                int have = 0;
                for (int i = 0; i < stage.Count; i++)
                {
                    var st = stage[i].Itemstack;
                    if (st == null || ShortCode(st) != offer.Key) continue;
                    var c = inv.GetBuyingConditionsSlot(st);
                    if (c?.TradeItem?.Stack == null) continue;
                    if (cond == null) cond = c;
                    if (c == cond) have += st.StackSize;
                }
                if (cond == null)
                {
                    bool carried = false;
                    for (int i = 0; i < stage.Count; i++) if (stage[i].Itemstack != null && ShortCode(stage[i].Itemstack) == offer.Key) carried = true;
                    throw new TaskFail(carried ? "the trader does not buy " + offer.Key + " (or not in this state: not fresh enough)"
                                               : "no " + offer.Key + " in the bag");
                }
                int keep;
                ReadFoodReserve();
                foodReserve.TryGetValue(offer.Key, out keep);
                keep += OfferedFoodReserve(offer.Key);
                if (keep > 0)
                {
                    have = Math.Max(0, have - keep);
                    notes.Add(keep + " " + offer.Key + " kept back (promised cargo)");
                }
                var ti = cond.TradeItem;
                int lot = Math.Max(1, ti.Stack.StackSize);
                int lots = (offer.Value < 0 ? have : Math.Min(have, offer.Value)) / lot;
                if (lots < 1) throw new TaskFail("the trader buys " + offer.Key + " by " + lot + "; I can sell " + have);
                int used;
                stockUse.TryGetValue(cond, out used);
                int demand = ti.Stock - used;
                if (demand <= 0) throw new TaskFail("the trader buys no more " + offer.Key + " now");
                if (lots > demand) { notes.Add("it buys only " + demand + " more lots of " + offer.Key); lots = demand; }
                if (ti.Price > 0)
                {
                    int afford = (traderMoney + cost - gain) / ti.Price;
                    if (afford <= 0) throw new TaskFail("the trader has no gears left to pay for " + offer.Key + " (" + traderMoney + ")");
                    if (lots > afford) { notes.Add("it can pay for only " + afford + " lots of " + offer.Key); lots = afford; }
                }
                int take = lots * lot;
                for (int i = 0; i < stage.Count && take > 0; i++)
                {
                    var st = stage[i].Itemstack;
                    if (st == null || ShortCode(st) != offer.Key || inv.GetBuyingConditionsSlot(st) != cond) continue;
                    var gone = stage[i].TakeOut(Math.Min(take, st.StackSize));
                    take -= gone.StackSize;
                    if (gone.Collectible is ITradeableCollectible tc) tc.OnDidTrade(t, gone, EnumTradeDirection.Buy);
                }
                stockUse[cond] = used + lots;
                gain += lots * ti.Price;
                sold.Add(lots * lot + " " + offer.Key);
            }

            // Money: the difference, as the trade window settles it.
            int net = cost - gain;
            int gears = GearsIn(stage);
            if (net > gears) throw new TaskFail("not enough gears: the trade costs " + net + " more than it brings, I have " + gears + " " + Gear);
            if (net > 0) MarketTake(stage, Gear, net);
            else if (net < 0)
            {
                var pay = new ItemStack(sapi.World.GetItem(new AssetLocation(Gear)), -net);
                MarketPut(stage, new List<ItemStack> { pay });
            }
            foreach (var parcel in parcels)
                if (parcel.Collectible is ITradeableCollectible tc) tc.OnDidTrade(t, parcel, EnumTradeDirection.Sell);
            MarketPut(stage, parcels);          // throws if the bag cannot hold it: nothing has changed yet

            // Done: the bag, then the trader's books.
            MarketApply(stage, bag);
            SaveBag();
            SyncGear();
            foreach (var kv in stockUse) { kv.Key.TradeItem.Stock -= kv.Value; kv.Key.MarkDirty(); }
            if (net > 0) inv.GiveToTrader(net);
            else if (net < 0) inv.DeductFromTrader(-net);
            var store = t.WatchedAttributes.GetTreeAttribute("traderInventory");
            if (store == null)
            {
                store = new TreeAttribute();
                t.WatchedAttributes["traderInventory"] = store;
            }
            inv.ToTreeAttributes(store);
            t.WatchedAttributes.MarkPathDirty("traderInventory");
            sapi.World.BlockAccessor.GetChunkAtBlockPos(t.ServerPos.AsBlockPos)?.MarkModified();
            try
            {
                t.AnimManager.StartAnimation(new AnimationMetaData { Animation = "nod", Code = "nod", Weight = 10, EaseOutSpeed = 10000, EaseInSpeed = 10000 });
            }
            catch { }
            SeeTraders(new[] { t });
            sapi.Logger.Audit("[ClaudeBot] " + botName + (sold.Count > 0 ? " sold " + string.Join(",", sold) : "") +
                              (bought.Count > 0 ? " bought " + string.Join(",", bought) : "") + " at trader " + t.ServerPos.AsBlockPos +
                              (net > 0 ? " and payed " + net : " and received " + (-net)) + " RG");

            var e = Ev("barter");
            e["trader"] = t.EntityId;
            e["name"] = TraderName(t);
            e["sold"] = new JArray(sold.ToArray());
            e["bought"] = new JArray(bought.ToArray());
            e["gears"] = -net;
            Emit(e);
            string res = (sold.Count > 0 ? "sold " + string.Join(", ", sold) : "") + (sold.Count > 0 && bought.Count > 0 ? "; " : "") +
                         (bought.Count > 0 ? "bought " + string.Join(", ", bought) : "") + " at " + TraderName(t) + "; " +
                         (net > 0 ? "paid " + net : "got " + (-net)) + " " + Gear + ", now " + GearsIn(bag);
            if (notes.Count > 0) res += " (" + string.Join("; ", notes) + ")";
            return res;
        }
    }
}
