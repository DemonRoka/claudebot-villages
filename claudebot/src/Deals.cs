using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>One deal with a player: the bot does something (a job, then maybe hands something over) for a price paid first.</summary>
    public class Deal
    {
        public int Id;
        public string Player;
        public string Text;             // what the bot does, in its words ("нарублю 20 брёвен дуба")
        public JArray Price;            // [{what, n, name}]: what the player pays (empty: for free)
        public JObject Task;            // the order the bot carries out once paid, or null (a sale: only the hand-over)
        public JObject Give;            // {what, n}: what the player gets when the work is done, or null
        public string State;            // offered, paid, working, delivering, done, failed, cancelled, expired, stopped
        public double Created, Paid, Closed;
        public string Note;             // the last word on it (the work's result, why it failed)
        public JArray PaidWith;         // what was actually taken from the player: [{code, n}]

        public bool Open => State == "offered" || State == "paid" || State == "working" || State == "delivering" || State == "stopped";

        public JObject ToJson()
        {
            var o = new JObject { ["id"] = Id, ["player"] = Player, ["text"] = Text, ["price"] = Price ?? new JArray(), ["state"] = State, ["created"] = Created };
            if (Task != null) o["task"] = Task;
            if (Give != null) o["give"] = Give;
            if (Paid > 0) o["paid"] = Paid;
            if (Closed > 0) o["closed"] = Closed;
            if (Note != null) o["note"] = Note;
            if (PaidWith != null) o["paidWith"] = PaidWith;
            return o;
        }

        public static Deal FromJson(JObject o) => new Deal
        {
            Id = (int?)o["id"] ?? 0,
            Player = (string)o["player"],
            Text = (string)o["text"] ?? "",
            Price = o["price"] as JArray ?? new JArray(),
            Task = o["task"] as JObject,
            Give = o["give"] as JObject,
            State = (string)o["state"] ?? "offered",
            Created = (double?)o["created"] ?? 0,
            Paid = (double?)o["paid"] ?? 0,
            Closed = (double?)o["closed"] ?? 0,
            Note = (string)o["note"],
            PaidWith = o["paidWith"] as JArray,
        };
    }

    /// <summary>
    /// Trade, hire and how the bot feels about each player. The bot's brain (Claude) offers deals and keeps the lists of
    /// what the bot offers and what it needs; the mod takes the payment from the player's bag (the [Оплатить] link in the
    /// bot's tab, or "да" there), starts the work, hands over the result and says it is done. Payment first, work after.
    /// Each bot keeps a standing with each player (-100..100): deals and gifts raise it, hitting the bot lowers it (and
    /// the other bots hear of it); the bot answers coldly or not at all when it is low.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        readonly List<Deal> deals = new List<Deal>();
        int nextDeal = 1;
        JArray offers = new JArray();           // [{id, text, price, task, give}]: what the bot offers anyone
        JArray wants = new JArray();            // [{id, text, what, n, pay}]: what it takes from players, and pays for
        readonly Dictionary<string, double> rep = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        readonly Dictionary<string, double> brainRepToday = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        double brainRepDay = -1;

        // ---- standing ----

        internal double Rep(string player)
        {
            double v;
            return player != null && rep.TryGetValue(player, out v) ? v : 0;
        }

        internal static string RepLevel(double v)
        {
            if (v <= -60) return "враждебное";
            if (v <= -20) return "неприязненное";
            if (v < 20) return "ровное";
            if (v < 60) return "дружеское";
            return "близкое";
        }

        /// <summary>Changes the standing with a player (kept within -100..100) and tells Claude why.</summary>
        internal void AddRep(string player, double delta, string why)
        {
            if (string.IsNullOrEmpty(player) || delta == 0) return;
            double before = Rep(player);
            double now = Math.Max(-100, Math.Min(100, before + delta));
            if (now == before) return;
            rep[player] = now;
            var e = Ev("rep");
            e["player"] = player;
            e["delta"] = Math.Round(now - before, 1);
            e["rep"] = Math.Round(now, 1);
            e["level"] = RepLevel(now);
            e["why"] = why;
            Emit(e);
            SaveMemory();
        }

        /// <summary>A player hit the bot: it holds that against them, and the other bots hear of it.</summary>
        internal void HitBy(IServerPlayer p)
        {
            if (WaryRules.On) Misdeed(p.PlayerName, -8, "hit me", "struck", false);     // (the village hears of it: Wary.cs)
            else
            {
                AddRep(p.PlayerName, -8, "hit me");
                foreach (ClaudeBotSystem b in mgr.Bots) if (b != this) b.AddRep(p.PlayerName, -3, "hit " + botName);
            }
            if (bot == null || p.Entity == null) return;
            Attend(p.Entity, 10);
            double r = Rep(p.PlayerName);
            if (Seconds - lastOuch > 8)
            {
                lastOuch = Seconds;
                // A soul: the blow is its "rep" event (why: hit me); the body flinches, the words are its own.
                if (!SoulMute("rage")) TellTo(p, r <= -60 ? "Уйди от меня." : r <= -20 ? "Ещё раз — и разговора не будет." : "Эй! Больно же.");
            }
        }

        double lastOuch = -100;

        // ---- the lists: what the bot offers and what it needs ----

        /// <summary>
        /// Order "trade": offer add|del, want add|del, clear, show. An offer: text=, price=what:n[:name],… (empty: free),
        /// task={order} and/or give=what:n. A want: what=, n=, pay=what:n[:name],… (what the bot pays for it), text=.
        /// </summary>
        string TradeOrder(JObject o)
        {
            string list = ((string)o["list"] ?? (string)o["kind"] ?? "").ToLowerInvariant();
            string act = ((string)o["act"] ?? "show").ToLowerInvariant();
            if (act == "buy") return BuyFromBot(o);
            if (act == "clear")
            {
                if (list != "want") offers = new JArray();
                if (list != "offer") wants = new JArray();
                SaveMemory();
                return "cleared";
            }
            if (act == "show") return "offers " + offers.ToString(Newtonsoft.Json.Formatting.None) + " wants " + wants.ToString(Newtonsoft.Json.Formatting.None);
            if (list != "offer" && list != "want") throw new TaskFail("trade offer|want add|del ... (or trade clear / trade show)");
            JArray arr = list == "offer" ? offers : wants;
            if (act == "del")
            {
                string id = (string)o["item"] ?? (string)o["text"];
                for (int i = 0; i < arr.Count; i++) if ((string)arr[i]["id"] == id) { arr.RemoveAt(i); SaveMemory(); return "removed " + id; }
                throw new TaskFail("no " + list + " " + id);
            }
            if (act != "add") throw new TaskFail("trade " + list + " add|del");
            string text = (string)o["text"];
            if (string.IsNullOrWhiteSpace(text)) throw new TaskFail("text= (what it is, in the bot's words)");
            var item = new JObject { ["text"] = text.Trim() };
            if (list == "offer")
            {
                item["price"] = ParseGoods(o["price"]);
                JObject task = TaskArg(o["task"]);
                if (task != null) item["task"] = task;
                JObject give = GiveArg(o["give"]);
                if (give != null) item["give"] = give;
                if (task == null && give == null) throw new TaskFail("an offer needs task={order} or give=what:n");
                item["id"] = "o" + NextListId(offers, "o");
                item["quote"] = Guid.NewGuid().ToString("N");
                if (o["contract"] != null) item["contract"] = (string)o["contract"];
                if (o["buyer"] != null) item["buyer"] = (string)o["buyer"];
            }
            else
            {
                string what = (string)o["what"];
                if (string.IsNullOrWhiteSpace(what)) throw new TaskFail("what= (part of the item code it wants)");
                item["what"] = what.Trim();
                item["n"] = Math.Max(1, (int?)o["n"] ?? 1);
                item["pay"] = ParseGoods(o["pay"]);
                item["id"] = "w" + NextListId(wants, "w");
            }
            arr.Add(item);
            SaveMemory();
            return "added " + item["id"];
        }

        static int NextListId(JArray arr, string prefix)
        {
            int n = 0;
            foreach (JToken t in arr)
            {
                int k;
                string id = (string)t["id"] ?? "";
                if (id.StartsWith(prefix) && int.TryParse(id.Substring(prefix.Length), out k)) n = Math.Max(n, k);
            }
            return n + 1;
        }

        /// <summary>Goods from an order: "bread:2:хлеба,cheese:1" or [{what,n,name}] or [[what,n],…]; empty/none: nothing.</summary>
        static JArray ParseGoods(JToken t)
        {
            var res = new JArray();
            if (t == null || t.Type == JTokenType.Null) return res;
            if (t is JArray a)
            {
                foreach (JToken x in a)
                {
                    if (x is JObject xo && xo["what"] != null) res.Add(new JObject { ["what"] = (string)xo["what"], ["n"] = Math.Max(1, (int?)xo["n"] ?? 1), ["name"] = (string)xo["name"] ?? (string)xo["what"] });
                    else if (x is JArray xa && xa.Count >= 2) res.Add(new JObject { ["what"] = (string)xa[0], ["n"] = Math.Max(1, (int)xa[1]), ["name"] = xa.Count > 2 ? (string)xa[2] : (string)xa[0] });
                    else if (x.Type == JTokenType.String) foreach (JToken y in ParseGoods(x)) res.Add(y);
                }
                return res;
            }
            string s = ((string)t ?? "").Trim();
            if (s == "" || s == "none" || s == "free" || s == "даром" || s == "бесплатно") return res;
            foreach (string part in s.Split(','))
            {
                string[] f = part.Trim().Split(':');
                if (f.Length == 0 || f[0].Trim() == "") continue;
                int n = 1;
                if (f.Length > 1 && !int.TryParse(f[1].Trim(), out n)) throw new TaskFail("goods as what:n[:name], comma between: " + part);
                res.Add(new JObject { ["what"] = f[0].Trim(), ["n"] = Math.Max(1, n), ["name"] = f.Length > 2 ? f[2].Trim() : f[0].Trim() });
            }
            return res;
        }

        static JObject GiveArg(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            if (t is JObject o) return o["what"] == null ? null : new JObject { ["what"] = (string)o["what"], ["n"] = Math.Max(1, (int?)o["n"] ?? 1) };
            JArray g = ParseGoods(t);
            if (g.Count == 0) return null;
            if (g.Count > 1) throw new TaskFail("give= one kind of thing (what:n)");
            return new JObject { ["what"] = g[0]["what"], ["n"] = g[0]["n"] };
        }

        /// <summary>task= as an order object (or its JSON text); checked to be a work order the bot knows, with sane arguments.</summary>
        JObject TaskArg(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            JObject task = t as JObject;
            if (task == null)
            {
                string s = ((string)t ?? "").Trim();
                if (s == "" || s == "none") return null;
                try { task = JObject.Parse(s); } catch (Exception e) { throw new TaskFail("task= a JSON order, {\"do\":\"chop\",...}: " + e.Message); }
            }
            string verb = (string)task["do"];
            if (string.IsNullOrEmpty(verb)) throw new TaskFail("task= needs \"do\"");
            task = (JObject)task.DeepClone();
            task.Remove("id");
            task.Remove("queue");
            task.Remove("say");
            Skill(verb, task);          // throws for an unknown work verb or bad arguments (nothing runs yet)
            return task;
        }

        // ---- deals ----

        Deal DealById(int id) => deals.Find(d => d.Id == id);

        internal Deal OpenDealOf(string player) => deals.FindLast(d => d.Open && string.Equals(d.Player, player, StringComparison.OrdinalIgnoreCase));

        /// <summary>
        /// Order "deal": act=offer (default) player=, text=, price=, task=, give= — offers a deal in the player's tab with
        /// [Оплатить] [Отказаться]; act=cancel deal=; act=resume deal= (a stopped or failed work again); act=done deal=
        /// (closes one the brain finished itself); act=refund deal= (gives back what was paid, from the bag).
        /// </summary>
        string DealOrder(JObject o)
        {
            string act = ((string)o["act"] ?? "offer").ToLowerInvariant();
            if (act == "offer")
            {
                string player = (string)o["player"] ?? talkPartner;
                if (string.IsNullOrWhiteSpace(player)) throw new TaskFail("deal with whom? player=Name");
                if (BotOf(Someone(player)) != null) throw new TaskFail("deals are for players; with a bot just agree and give");
                string text = (string)o["text"];
                if (string.IsNullOrWhiteSpace(text)) throw new TaskFail("text= what the bot will do, in its words");
                var d = new Deal
                {
                    Player = player,
                    Text = text.Trim().TrimEnd('.'),
                    Price = ParseGoods(o["price"]),
                    Task = TaskArg(o["task"]),
                    Give = GiveArg(o["give"]),
                    State = "offered",
                    Created = Now(),
                };
                if (d.Task == null && d.Give == null) throw new TaskFail("a deal needs task={order} and/or give=what:n");
                d.Id = nextDeal++;                  // only once it is a deal: a rejected one takes no number
                foreach (Deal old in deals)
                {
                    if (old.State == "offered" && string.Equals(old.Player, player, StringComparison.OrdinalIgnoreCase)) Close(old, "cancelled", "replaced by deal " + d.Id);
                }
                deals.Add(d);
                Trim();
                SaveMemory();
                var p = PlayerByName(player) as IServerPlayer;
                bool soul = SoulOn;
                // A soul: the terms and the links in the tab as its interface; what to say of it is the soul's (and no letter).
                if (p != null && soul) UiLine(p, "Уговор: " + d.Text + " — " + (d.Price.Count == 0 ? "даром" : PriceText(d.Price)), DealLinks(d));
                else if (p != null) TellTo(p, Capital(d.Text) + ". " + (d.Price.Count == 0 ? "Даром." : "Цена: " + PriceText(d.Price) + "."), DealLinks(d));
                else if (!soul) Letter(player, Capital(d.Text) + ". " + (d.Price.Count == 0 ? "Даром." : "Цена: " + PriceText(d.Price) + ".") + " Загляни ко мне, договоримся.");
                DealEvent(d, "offered");
                return "deal " + d.Id + " offered to " + player + (p == null ? (soul ? " (not online: my tab shows it when they open it; tell them of it yourself)" :" (not online: told when they come)") : "");
            }
            int id = (int?)o["deal"] ?? (int?)o["n"] ?? 0;      // not "id": that is the order's own
            Deal dd = DealById(id);
            if (dd == null) throw new TaskFail("no deal " + id);
            var pl = PlayerByName(dd.Player) as IServerPlayer;
            switch (act)
            {
                case "cancel":
                    if (!dd.Open) throw new TaskFail("deal " + id + " is " + dd.State);
                    if (job != null && job.Id.StartsWith("d" + dd.Id)) StopAll("deal " + dd.Id + " cancelled");
                    Close(dd, "cancelled", (string)o["text"]);
                    // A soul's own order: it says what it will itself (so for done and refund).
                    if (pl != null && !SoulMute(null)) TellTo(pl, "Уговор отменён: " + dd.Text + (dd.PaidWith != null && dd.PaidWith.Count > 0 ? ". Плату верну, если скажешь." : "."));
                    return "cancelled";
                case "resume":
                    if (dd.State != "stopped" && dd.State != "failed" && dd.State != "paid") throw new TaskFail("deal " + id + " is " + dd.State);
                    StartDeal(dd);
                    return "resumed";
                case "done":
                    Close(dd, "done", (string)o["text"]);
                    AddRep(dd.Player, 3, "deal " + dd.Id + " done");
                    if (pl != null && !SoulMute(null)) TellTo(pl, "Готово: " + dd.Text + ".");
                    return "closed as done";
                case "refund":
                    if (dd.PaidWith == null || dd.PaidWith.Count == 0) throw new TaskFail("nothing was paid for deal " + id);
                    if (pl == null || pl.Entity == null) throw new TaskFail(dd.Player + " is not online");
                    int back = 0;
                    foreach (JToken t in dd.PaidWith)
                    {
                        string code = (string)t["code"];
                        int n = (int?)t["n"] ?? 0;
                        while (n > 0)
                        {
                            ItemStack st = TakeOut(s => s != null && CodeOf(s) == code, n);
                            if (st == null) break;
                            n -= st.StackSize;
                            back += st.StackSize;
                            GiveToPlayer(pl, st);
                        }
                    }
                    dd.PaidWith = new JArray();
                    if (dd.Open) Close(dd, "cancelled", "refunded");
                    if (!SoulMute(null)) TellTo(pl, back > 0 ? "Возвращаю плату." : "Платы у меня уже нет.");
                    return "refunded " + back;
                default:
                    throw new TaskFail("deal act=offer|cancel|resume|done|refund");
            }
        }

        static string Capital(string s) => string.IsNullOrEmpty(s) ? s : char.ToUpper(s[0]) + s.Substring(1);

        string DealLinks(Deal d)
        {
            if (d.State != "offered") return null;
            return Link(d.Price.Count == 0 ? "Принять" : "Оплатить", "pay " + d.Id) + " " + Link("Отказаться", "cancel " + d.Id);
        }

        static string PriceText(JArray price)
        {
            if (price == null || price.Count == 0) return "даром";
            var parts = new List<string>();
            foreach (JToken t in price) parts.Add((string)t["name"] + " ×" + (int)t["n"]);
            return string.Join(", ", parts);
        }

        static string DealStateText(Deal d)
        {
            switch (d.State)
            {
                case "offered": return "ждёт оплаты";
                case "paid": return "оплачен, скоро возьмусь";
                case "working": return "делаю";
                case "delivering": return "несу тебе";
                case "stopped": return "прерван, скоро продолжу";
                default: return d.State;
            }
        }

        void Close(Deal d, string state, string note)
        {
            d.State = state;
            d.Closed = Now();
            if (note != null) d.Note = note;
            SaveMemory();
            DealEvent(d, state);
        }

        void DealEvent(Deal d, string what)
        {
            var e = Ev("deal");
            e["event"] = what;
            e["deal"] = d.ToJson();
            e["rep"] = Math.Round(Rep(d.Player));
            Emit(e);
        }

        /// <summary>Keeps the open deals and the last 20 closed ones.</summary>
        void Trim()
        {
            int closed = 0;
            for (int i = deals.Count - 1; i >= 0; i--)
            {
                if (deals[i].Open) continue;
                if (++closed > 20) deals.RemoveAt(i);
            }
        }

        /// <summary>The player pays (the [Оплатить] link, "да" in the tab): the price comes out of their bag, then the work starts.</summary>
        internal void PayDeal(IServerPlayer p, int id)
        {
            Deal d = id > 0 ? DealById(id) : OpenDealOf(p.PlayerName);
            // For a soul the answers are grey lines of the tab and a "refused" deal event (Talk.cs DealAnswer).
            if (d == null || !string.Equals(d.Player, p.PlayerName, StringComparison.OrdinalIgnoreCase))
            {
                DealAnswer(p, "У нас с тобой нет такого уговора.", "Такого уговора нет.", null, "pay: no such deal");
                return;
            }
            if (d.State != "offered")
            {
                string st = d.Open ? DealStateText(d) : d.State == "done" ? "выполнен" : "закрыт";
                DealAnswer(p, "Этот уговор уже " + st + ".", "Уговор уже " + st + ".", null, "pay: the deal is " + d.State, d);
                return;
            }
            // One it cannot stand: refused by the mod — but not for a soul, which offered the deal itself and may call it off
            // (deal act=cancel); the standing is in the deal event.
            if (Rep(p.PlayerName) <= -60 && !SoulOn)
            {
                TellTo(p, "С тобой я дел не веду.");
                return;
            }
            if (d.Price.Count > 0 && !Near(p, 8))
            {
                DealAnswer(p, "Подойди ко мне — рассчитаемся.", "Чтобы заплатить, подойди ближе.", DealLinks(d), "pay: they are too far to pay", d);
                return;
            }
            var missing = new List<string>();
            var lacking = new List<string>();       // for the resident: what is short, never how many the player carries
            foreach (JToken t in d.Price)
            {
                int n = (int)t["n"], have = CountPlayer(p, Matcher((string)t["what"]));
                if (have < n) { missing.Add((string)t["name"] + " ×" + (n - have)); lacking.Add((string)t["name"]); }
            }
            if (missing.Count > 0)
            {
                DealAnswer(p, "Не хватает: " + string.Join(", ", missing) + ".", "Для оплаты не хватает: " + string.Join(", ", missing) + ".", DealLinks(d),
                    "pay: they lack " + string.Join(", ", lacking), d);
                return;
            }
            var paid = new JArray();
            foreach (JToken t in d.Price)
            {
                foreach (ItemStack st in TakeFromPlayer(p, Matcher((string)t["what"]), (int)t["n"]))
                {
                    paid.Add(new JObject { ["code"] = CodeOf(st), ["n"] = st.StackSize });
                    ItemStack rest = PutInBag(st);
                    if (rest != null && bot != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
                }
            }
            d.PaidWith = paid;
            d.State = "paid";
            d.Paid = Now();
            SaveMemory();
            if (d.Price.Count > 0) AddRep(p.PlayerName, 2, "paid for deal " + d.Id);
            DealEvent(d, "paid");
            if (!SoulMute("nod")) TellTo(p, d.Price.Count == 0 ? "Договорились." : "Плату принял" + G("", "а") + ". Берусь.");
            StartDeal(d);
        }

        /// <summary>Testing only (no players in the sandbox): a deal counts as paid with nothing taken, and the work starts.</summary>
        string DebugPay(int id)
        {
            Deal d = DealById(id);
            if (d == null || d.State != "offered") throw new TaskFail("no offered deal " + id);
            d.PaidWith = new JArray();
            d.State = "paid";
            d.Paid = Now();
            DealEvent(d, "paid");
            StartDeal(d);
            return "deal " + id + " paid (debug), " + d.State;
        }

        internal void CancelDealBy(IServerPlayer p, int id)
        {
            Deal d = id > 0 ? DealById(id) : OpenDealOf(p.PlayerName);
            if (d == null || !string.Equals(d.Player, p.PlayerName, StringComparison.OrdinalIgnoreCase) || !d.Open)
            {
                DealAnswer(p, "Отменять нечего.", "Отменять нечего.", null, "cancel: no open deal");
                return;
            }
            if (d.State != "offered")
            {
                DealAnswer(p, "Плата уже у меня, работа идёт. Если что-то не так — скажи, решим.", "Уговор уже оплачен, его не отменить кнопкой.", null,
                    "cancel: they want to call off the deal, paid already and in work", d);
                return;
            }
            Close(d, "cancelled", "the player declined");
            if (!SoulMute("shrug")) TellTo(p, "Ладно, нет так нет.");
        }

        /// <summary>The paid work starts: after the bot's own work in hand if that is another deal, else instead of it.</summary>
        void StartDeal(Deal d)
        {
            var p = PlayerByName(d.Player) as IServerPlayer;
            try
            {
                if (d.Task != null)
                {
                    var o = (JObject)d.Task.DeepClone();
                    o["id"] = "d" + d.Id;
                    if (o["player"] == null) o["player"] = d.Player;
                    o["queue"] = job != null && job.Id.StartsWith("d", StringComparison.Ordinal);
                    d.State = "working";
                    Order("d" + d.Id, (string)o["do"], o);
                }
                else Deliver(d);
            }
            catch (TaskFail f)
            {
                d.State = "stopped";
                d.Note = f.Message;
                SaveMemory();
                DealEvent(d, "stopped");
                if (p != null && !SoulMute(null)) TellTo(p, "Пока не могу взяться — подожди немного, я скажу.");
            }
        }

        /// <summary>The work is done: what the deal hands over goes to the player (the bot brings it), or it is done.</summary>
        void Deliver(Deal d)
        {
            if (d.Give == null)
            {
                Finish(d, null);
                return;
            }
            d.State = "delivering";
            SaveMemory();
            var o = new JObject { ["do"] = "give", ["what"] = d.Give["what"], ["n"] = d.Give["n"], ["player"] = d.Player, ["queue"] = true, ["id"] = "d" + d.Id + "g" };
            try
            {
                Order("d" + d.Id + "g", "give", o);
            }
            catch (TaskFail f)
            {
                d.State = "stopped";
                d.Note = f.Message;
                SaveMemory();
                DealEvent(d, "stopped");
            }
        }

        void Finish(Deal d, string note)
        {
            Close(d, "done", note);
            AddRep(d.Player, 3, "deal " + d.Id + " done");
            var p = PlayerByName(d.Player) as IServerPlayer;
            string line = "Готово: " + d.Text + ".";
            if (SoulMute(null)) return;         // a soul: the deal's "done" event; whether to go and tell, and how, is its own
            if (p == null) Letter(d.Player, line);
            else if (bot != null && p.Entity != null && p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 6 && d.Give == null)
            {
                // Come and say so, as one does.
                var o = new JObject { ["do"] = "tell", ["player"] = d.Player, ["text"] = line, ["queue"] = true, ["id"] = "d" + d.Id + "t" };
                try { Order("d" + d.Id + "t", "tell", o); } catch (TaskFail) { TellTo(p, line); }
            }
            else TellTo(p, line);
        }

        /// <summary>A job ended (Jobs.cs): the deal it belongs to goes on (hand-over), is done, or stops.</summary>
        void DealJobEnded(string jobId, string state, string msg)
        {
            if (jobId == null || jobId.Length < 2 || jobId[0] != 'd' || !char.IsDigit(jobId[1])) return;
            int k = 1;
            while (k < jobId.Length && char.IsDigit(jobId[k])) k++;
            int id = int.Parse(jobId.Substring(1, k - 1));
            string part = jobId.Substring(k);       // "": the work, "g": the hand-over, "t": coming to say it is done
            Deal d = DealById(id);
            if (d == null || part == "t") return;
            if (state == "done")
            {
                d.Note = msg;
                if (part == "") Deliver(d);
                else Finish(d, msg);
                return;
            }
            d.State = state == "stopped" ? "stopped" : "failed";
            d.Note = msg;
            SaveMemory();
            DealEvent(d, d.State);
            var p = PlayerByName(d.Player) as IServerPlayer;
            if (p != null && d.State == "failed" && !SoulMute(null)) TellTo(p, "С твоим заказом заминка: " + d.Text + ". Сейчас разберусь.");
        }

        /// <summary>Every second: offers nobody paid for within 15 minutes lapse.</summary>
        void DealsTick()
        {
            double now = Now();
            foreach (Deal d in deals.ToArray())
            {
                if (d.State == "offered" && now - d.Created > 900) Close(d, "expired", null);
            }
        }

        // ---- the trade list in the tab ----

        internal void ShowTrade(IServerPlayer p)
        {
            // A soul: the lists are the tab's interface, grey (UiLine), shown to anyone — the soul hears that the player
            // looked at them, with their standing, and decides about them itself.
            bool soul = SoulOn;
            if (!soul && Rep(p.PlayerName) <= -60)
            {
                TellTo(p, "Ничего я тебе не продам.");
                return;
            }
            if (soul)
            {
                var e = Ev("deal");
                e["event"] = "tradeShown";
                e["player"] = p.PlayerName;
                e["offers"] = offers.Count;
                e["wants"] = wants.Count;
                e["rep"] = Math.Round(Rep(p.PlayerName));
                e["repLevel"] = RepLevel(Rep(p.PlayerName));
                Emit(e);
            }
            if (offers.Count == 0 && wants.Count == 0)
            {
                if (soul) UiLine(p, "Предложений сейчас нет.");
                else TellTo(p, "Сейчас мне нечего предложить. Скажи, что нужно, — подумаю.");
                return;
            }
            foreach (JToken o in offers)
            {
                string text = "Предлагаю: " + (string)o["text"] + " — " + PriceText(o["price"] as JArray) + ".";
                string link = Link(((JArray)o["price"]).Count == 0 ? "Взять" : "Заказать", "order " + (string)o["id"]);
                if (soul) UiLine(p, "Предложение: " + (string)o["text"] + " — " + PriceText(o["price"] as JArray), link);
                else TellTo(p, text, link);
            }
            foreach (JToken w in wants)
            {
                string link = Link("Отдать", "sell " + (string)w["id"]);
                if (soul) UiLine(p, "Нужно: " + (string)w["text"] + " ×" + (int)w["n"] + " — плата " + PriceText(w["pay"] as JArray), link);
                else TellTo(p, "Нужно: " + (string)w["text"] + " ×" + (int)w["n"] + " — дам " + PriceText(w["pay"] as JArray) + ".", link);
            }
        }

        /// <summary>[Заказать] on an offer: a deal of it for this player, paid at once if they have the price.</summary>
        internal void OrderOffer(IServerPlayer p, string offerId)
        {
            JToken of = null;
            foreach (JToken o in offers) if ((string)o["id"] == offerId) of = o;
            if (of == null || of["buyer"] != null)
            {
                DealAnswer(p, "Этого я уже не предлагаю.", "Этого предложения уже нет.", null, "order: the offer " + offerId + " is gone");
                return;
            }
            var order = new JObject { ["act"] = "offer", ["player"] = p.PlayerName, ["text"] = of["text"], ["price"] = of["price"] };
            if (of["task"] != null) order["task"] = of["task"];
            if (of["give"] != null) order["give"] = of["give"];
            try
            {
                DealOrder(order);
            }
            catch (TaskFail f)
            {
                DealAnswer(p, "Сейчас не выйдет.", "Сейчас не выходит.", null, "order of offer " + offerId + ": " + f.Message);
                Log("offer " + offerId + ": " + f.Message);
                return;
            }
            PayDeal(p, nextDeal - 1);
        }

        /// <summary>[Отдать] on a want: the player's things go to the bot, the bot pays from its bag (what it has of it).</summary>
        internal void SellWant(IServerPlayer p, string wantId)
        {
            JToken w = null;
            foreach (JToken x in wants) if ((string)x["id"] == wantId) w = x;
            if (w == null)
            {
                DealAnswer(p, "Это мне уже не нужно.", "Это уже не нужно.", null, "sell: the want " + wantId + " is gone");
                return;
            }
            if (!Near(p, 8))
            {
                DealAnswer(p, "Неси сюда, ко мне.", "Чтобы отдать, подойди ближе.", null, "sell: they are too far to hand " + (string)w["text"] + " over");
                return;
            }
            int n = (int)w["n"];
            var match = Matcher((string)w["what"]);
            int have = CountPlayer(p, match);
            if (have < n)
            {
                DealAnswer(p, "Мне нужно " + (string)w["text"] + " ×" + n + ", а у тебя " + have + ".", "Нужно " + (string)w["text"] + " ×" + n + ", с собой " + have + ".",
                    null, "sell: they have not " + n + " " + (string)w["text"] + " on them");
                return;
            }
            JArray pay = w["pay"] as JArray ?? new JArray();
            foreach (JToken t in pay)
            {
                if (CountCarried(Matcher((string)t["what"])) < (int)t["n"])
                {
                    DealAnswer(p, "Мне сейчас нечем заплатить: кончилось " + (string)t["name"] + ".", null, null,
                        "sell: I have not the pay for it (" + (string)t["name"] + " ×" + (int)t["n"] + ")");
                    return;
                }
            }
            int got = 0;
            foreach (ItemStack st in TakeFromPlayer(p, match, n))
            {
                got += st.StackSize;
                ItemStack rest = PutInBag(st);
                if (rest != null && bot != null) sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.Add(0, 0.5, 0));
            }
            foreach (JToken t in pay)
            {
                int left = (int)t["n"];
                while (left > 0)
                {
                    ItemStack st = TakeOut(Matcher((string)t["what"]), left);
                    if (st == null) break;
                    left -= st.StackSize;
                    GiveToPlayer(p, st);
                }
            }
            wants.Remove(w);
            SaveMemory();
            AddRep(p.PlayerName, 3, "brought me " + (string)w["text"]);
            if (!SoulMute("nod")) TellTo(p, "Спасибо! " + (pay.Count > 0 ? "Держи " + PriceText(pay) + "." : ""));
            var e = Ev("deal");
            e["event"] = "bought";
            e["player"] = p.PlayerName;
            e["want"] = w;
            e["got"] = got;
            Emit(e);
        }

        readonly Dictionary<string, double> lastThanks = new Dictionary<string, double>();     // giver -> when thanked (HandOver)

        /// <summary>Shift + right click with something in hand: the player hands it to the bot (a gift; wanted things count more).</summary>
        internal void HandOver(IServerPlayer p, ItemSlot slot)
        {
            if (slot == null || slot.Empty || bag == null) return;
            ItemStack st = slot.TakeOutWhole();
            slot.MarkDirty();
            string code = CodeOf(st);
            int n = st.StackSize;
            ItemStack rest = PutInBag(st);
            if (rest != null)
            {
                if (!p.InventoryManager.TryGiveItemstack(rest, true)) sapi.World.SpawnItemEntity(rest, p.Entity.ServerPos.XYZ.Add(0, 0.5, 0));
                if (!SoulMute("shrug")) TellTo(p, "Мне это некуда положить.");
                else
                {
                    var full = Ev("gift");              // the soul hears it: handed back, the bag is full
                    full["from"] = p.PlayerName;
                    full["what"] = code;
                    full["n"] = rest.StackSize;
                    full["returned"] = "my bag is full";
                    Emit(full);
                }
                if (rest.StackSize >= n) return;
                n -= rest.StackSize;                    // what the bag kept: the gift (a price list's pay, pricelist.py) is that much
            }
            bool wanted = false;
            foreach (JToken w in wants) if (Matcher((string)w["what"])(st)) wanted = true;
            bool food = st.Collectible.GetNutritionProperties(sapi.World, st, bot) != null && Hunger != null && Hunger.Saturation < Hunger.MaxSaturation * 0.6f;
            AddRep(p.PlayerName, wanted || food ? 3 : 1, "gave me " + n + " " + code);
            // Once per giver for a handful of stacks given at once (12.10 three stacks — «Спасибо.» three times running).
            double thankedAt;
            if (!lastThanks.TryGetValue(p.PlayerName, out thankedAt) || Seconds - thankedAt > 10)
            {
                if (!SoulMute("nod")) TellTo(p, wanted || food ? "Вот это кстати! Спасибо." : "Спасибо.");
                lastThanks[p.PlayerName] = Seconds;
            }
            var e = Ev("gift");
            e["from"] = p.PlayerName;
            e["what"] = code;
            e["n"] = n;
            Emit(e);
        }

        /// <summary>Order "rep": the brain's view of a player changes (at most 5 at a time, 15 a day each way).</summary>
        string RepOrder(JObject o, string orderId)
        {
            string player = (string)o["player"];
            if (string.IsNullOrWhiteSpace(player)) throw new TaskFail("player=");
            if (o["set"] != null)
            {
                // The admin (Claude Code, the panel), not the bot's own agent: sets it outright.
                if (orderId != null && orderId.StartsWith("a", StringComparison.Ordinal)) throw new TaskFail("only the admin sets a standing outright; use delta=");
                AddRep(player, Math.Max(-100, Math.Min(100, (double)o["set"])) - Rep(player), (string)o["why"] ?? (string)o["text"] ?? "set by the admin");
                return player + ": " + Math.Round(Rep(player)) + " (" + RepLevel(Rep(player)) + ")";
            }
            if (o["delta"] == null) return player + ": " + Math.Round(Rep(player)) + " (" + RepLevel(Rep(player)) + ")";
            double delta = Math.Max(-5, Math.Min(5, (double)o["delta"]));
            double day = Math.Floor(sapi.World.Calendar.TotalDays);
            if (day != brainRepDay)
            {
                brainRepDay = day;
                brainRepToday.Clear();
            }
            double used;
            brainRepToday.TryGetValue(player, out used);
            if (Math.Abs(used + delta) > 15) throw new TaskFail("enough changes for " + player + " today (" + used + ")");
            brainRepToday[player] = used + delta;
            AddRep(player, delta, (string)o["why"] ?? (string)o["text"] ?? "my own view");
            return player + ": " + Math.Round(Rep(player)) + " (" + RepLevel(Rep(player)) + ")";
        }

        bool Near(IServerPlayer p, double within) => bot != null && p.Entity != null && p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= within;

        // ---- the player's bag ----

        IEnumerable<ItemSlot> PlayerSlots(IServerPlayer p)
        {
            IInventory hotbar = p.InventoryManager.GetOwnInventory("hotbar");
            if (hotbar != null)
            {
                for (int i = 0; i < hotbar.Count; i++) if (i != 10) yield return hotbar[i];     // 10: the skill slot
            }
            IInventory pack = p.InventoryManager.GetOwnInventory("backpack");
            if (pack != null)
            {
                for (int i = 4; i < pack.Count; i++) yield return pack[i];        // 0-3 are the bags themselves
            }
        }

        int CountPlayer(IServerPlayer p, System.Func<ItemStack, bool> match)
        {
            int n = 0;
            foreach (ItemSlot s in PlayerSlots(p)) if (s != null && !s.Empty && match(s.Itemstack)) n += s.StackSize;
            return n;
        }

        List<ItemStack> TakeFromPlayer(IServerPlayer p, System.Func<ItemStack, bool> match, int n)
        {
            var res = new List<ItemStack>();
            foreach (ItemSlot s in PlayerSlots(p))
            {
                if (n <= 0) break;
                if (s == null || s.Empty || !match(s.Itemstack)) continue;
                ItemStack st = s.TakeOut(Math.Min(n, s.StackSize));
                s.MarkDirty();
                if (st == null) continue;
                n -= st.StackSize;
                res.Add(st);
            }
            return res;
        }

        void GiveToPlayer(IServerPlayer p, ItemStack st)
        {
            if (!p.InventoryManager.TryGiveItemstack(st, true) || st.StackSize > 0)
            {
                if (st.StackSize > 0) sapi.World.SpawnItemEntity(st, p.Entity.ServerPos.XYZ.Add(0, 0.5, 0));
            }
        }

        // ---- kept in the savegame with the bot's memory ----

        void SaveTrade(JObject m)
        {
            var dj = new JArray();
            foreach (Deal d in deals) dj.Add(d.ToJson());
            m["deals"] = dj;
            m["nextDeal"] = nextDeal;
            m["offers"] = offers;
            m["wants"] = wants;
            var rj = new JObject();
            foreach (var kv in rep) rj[kv.Key] = Math.Round(kv.Value, 2);
            m["rep"] = rj;
            var lj = new JArray();
            foreach (JObject l in letters) lj.Add(l);
            m["letters"] = lj;
        }

        void LoadTrade(JObject m)
        {
            deals.Clear();
            if (m["deals"] is JArray dj) foreach (JToken t in dj) if (t is JObject o) deals.Add(Deal.FromJson(o));
            nextDeal = Math.Max((int?)m["nextDeal"] ?? 1, 1);
            foreach (Deal d in deals) nextDeal = Math.Max(nextDeal, d.Id + 1);
            offers = m["offers"] as JArray ?? new JArray();
            wants = m["wants"] as JArray ?? new JArray();
            rep.Clear();
            if (m["rep"] is JObject rj) foreach (var kv in rj) rep[kv.Key] = (double)kv.Value;
            letters.Clear();
            if (m["letters"] is JArray lj) foreach (JToken t in lj) if (t is JObject o) letters.Add(o);
        }

        /// <summary>For the state file: the lists, the open deals and the last few closed, the standings.</summary>
        JObject TradeJson()
        {
            var t = new JObject { ["offers"] = offers, ["wants"] = wants };
            var dj = new JArray();
            foreach (Deal d in deals) if (d.Open || Now() - d.Closed < 3600) dj.Add(d.ToJson());
            t["deals"] = dj;
            var rj = new JObject();
            foreach (var kv in rep) rj[kv.Key] = new JObject { ["rep"] = Math.Round(kv.Value), ["level"] = RepLevel(kv.Value) };
            t["rep"] = rj;
            if (WaryRules.On) t["wary"] = WaryJson();          // own and the village's standing (Wary.cs)
            if (letters.Count > 0) t["letters"] = letters.Count;
            return t;
        }
    }
}
