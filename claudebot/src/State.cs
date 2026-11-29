using System;
using System.IO;
using System.Runtime.CompilerServices;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>claudebots/N/state.json: what Claude needs at a glance, rewritten every second.</summary>
    public partial class ClaudeBotSystem
    {
        int stateFails;            // state writes failed in a row

        void WriteState(float dt)
        {
            try
            {
                var s = new JObject
                {
                    ["ts"] = Math.Round(Now(), 2),
                    ["ver"] = Version,
                    ["ironworks"] = 1,
                    ["navigationNetwork"] = 1,
                    ["workplaces"] = 1,
                    ["workplanResume"] = 1,
                    ["workCheckpoint"] = 1,
                    ["forestryResume"] = 1,
                    ["workRecipeBook"] = 1,
                    ["foodVariants"] = 1,
                    ["barrelProcess"] = 1,
                    ["roadPreparation"] = 1,
                    ["botId"] = def.Id,
                    ["name"] = botName,
                    ["date"] = sapi.World.Calendar.PrettyDate(),
                    ["mapSize"] = new JArray(sapi.WorldManager.MapSizeX, sapi.WorldManager.MapSizeY, sapi.WorldManager.MapSizeZ),
                };
                if (lastPos != null) s["lastPos"] = Arr(lastPos);
                if (bot != null && bot.Alive)
                {
                    lastPos = bot.ServerPos.XYZ;
                    TickWatch.Part("state body");
                    s["bot"] = BotJson();
                    if (sensesNow != null) s["senses"] = sensesNow;     // what the body feels, every ~5 s (Senses.cs)
                    if (sightNow != null) s["sight"] = sightNow;        // what is in plain sight, for a soul (Eyes.cs)
                }
                JObject stuck = StuckJson();        // {since, reason, where, fails} while it is stuck (Stuck.cs)
                if (stuck != null) s["stuck"] = stuck;
                TickWatch.Part("state around");
                var players = new JArray();
                foreach (IPlayer p in sapi.World.AllOnlinePlayers)
                {
                    var sp = p as IServerPlayer;
                    if (sp == null || p.Entity == null || sp.ConnectionState != EnumClientState.Playing) continue;
                    var pj = new JObject { ["name"] = p.PlayerName, ["pos"] = Arr(p.Entity.ServerPos.XYZ) };
                    if (bot != null) pj["dist"] = Math.Round(p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1);
                    string held = CodeOf(p.Entity.RightHandItemSlot);
                    if (held != null) pj["held"] = held;
                    players.Add(pj);
                }
                s["players"] = players;
                s["foodReserve"] = FoodReserveJson();
                s["trade"] = TradeJson();               // offers, wants, deals, standings (Deals.cs)
                if (bot != null) s["items"] = ItemsJson(bot.ServerPos.XYZ, 16);
                TickWatch.Part("state text");
                string text = s.ToString(Formatting.None);
                // Written on the writer's thread (FolderWatch.cs FileWriter; 28.11 stage Г: the write and the rename on
                // the main thread, a resident's every second); a reader holding the file just then is that thread's worry.
                // (dt 0: asked outside the tick — a place, a remove, a move in the panel — whose answer the reader acts on
                // at once: written here and now, as before)
                FileWriter.Put(statePath, text, w => sapi.Logger.Warning("[ClaudeBot] state: " + w), dt == 0);
                stateFails = 0;
            }
            catch (Exception e)
            {
                if (++stateFails == 10) sapi.Logger.Warning("[ClaudeBot] state: no state made for 10 s: " + e);
            }
        }

        JObject BotJson()
        {
            var b = new JObject
            {
                ["name"] = botName,
                ["botId"] = def.Id,
                ["female"] = def.Female,
                ["id"] = bot.EntityId,
                ["pos"] = Arr(bot.ServerPos.XYZ),
                ["yaw"] = Math.Round(bot.ServerPos.Yaw, 2),
                ["alone"] = bot.IsTracked == 0,
                ["onGround"] = bot.OnGround,
                ["swimming"] = bot.Swimming,
            };
            ITreeAttribute health = bot.WatchedAttributes.GetTreeAttribute("health");
            if (health != null)
            {
                b["hp"] = Math.Round(health.GetFloat("currenthealth"), 1);
                b["hpMax"] = Math.Round(health.GetFloat("maxhealth"), 1);
            }
            EntityBehaviorHunger hunger = Hunger;
            if (hunger != null)
            {
                b["sat"] = Math.Round(hunger.Saturation);
                b["satMax"] = Math.Round(hunger.MaxSaturation);
            }
            if (bot.Attributes.HasAttribute("claudebotSpawn"))
            {
                ITreeAttribute sp = bot.Attributes.GetTreeAttribute("claudebotSpawn");
                b["spawn"] = new JArray(sp.GetInt("x"), sp.GetInt("y"), sp.GetInt("z"));
            }
            JObject stuck = StuckJson();
            if (stuck != null) b["stuck"] = stuck;                  // the same as the state's own "stuck" (Stuck.cs)
            JArray unreach = DigUnreachJson();
            if (unreach != null) b["digUnreach"] = unreach;         // cells a dig could not get at lately (Digging.cs)
            JArray owed = DoorDebtJson();
            if (owed != null) b["doorsOwed"] = owed;              // doors it opened and has not shut yet (DoorDebt.cs)
            FightJson(b);                                           // a fight now, the last one (Defense.cs)
            if (job != null) b["task"] = job.Verb + " " + job.Id + (job.Status.Length > 0 ? ": " + job.Status : "");
            else if (strolling) b["idle"] = "stroll";           // with nothing to do: strolls about its zone (Idle.cs)
            else if (holding) b["idle"] = "hold";               // told to wait here
            if (queue.Count > 0)
            {
                var q = new JArray();
                foreach (BotJob j in queue) q.Add(j.Verb + " " + j.Id);
                b["queue"] = q;
            }
            TickWatch.Part("state bag");
            b["hands"] = new JObject { ["right"] = SlotJson(bot.RightHandItemSlot), ["left"] = SlotJson(bot.LeftHandItemSlot) };
            var bagj = new JArray();
            if (bag != null)
            {
                for (int i = 0; i < bag.Count; i++)
                {
                    if (bag[i].Empty) continue;
                    JObject sj = StackJson(bag[i].Itemstack, i);
                    if (RottenFood(bag[i])) sj["rotten"] = true;      // a bowl or pot of rot: not food (Rinse.cs)
                    AddShaping(sj, bag[i].Itemstack);
                    bagj.Add(sj);
                }
            }
            b["bag"] = bagj;
            b["heldLiquids"] = HeldLiquids();
            TickWatch.Part("state work files");
            JObject forest = Known(ForestFile, ref forestKnown);
            if (forest != null) b["forestry"] = forest;
            JObject production = Known(ProductionFile, ref productionKnown);
            if (production != null) b["production"] = production;
            TickWatch.Part("state gear, look");
            var gear = new JArray();
            IInventory inv = GearInventory();
            if (inv != null)
            {
                for (int i = 0; i < inv.Count; i++)
                {
                    if (inv[i] == bot.RightHandItemSlot || inv[i] == bot.LeftHandItemSlot) continue;
                    string c = CodeOf(inv[i]);
                    if (c != null) gear.Add(c);
                }
            }
            if (packs != null)
            {
                for (int i = 0; i < packs.Count; i++)
                {
                    string c = CodeOf(packs[i]);
                    if (c != null) gear.Add(c);
                }
            }
            b["gear"] = gear;

            // The same record as AdminLink writes for a player, so the admin panel shows the bot like one:
            // position and facing for the map, look and clothes for the figure, hands and bag as hotbar and backpack.
            Vec3d at = bot.ServerPos.XYZ;
            b["uid"] = "claudebot-" + bot.EntityId;
            b["x"] = Math.Round(at.X, 2);
            b["y"] = Math.Round(at.Y, 2);
            b["z"] = Math.Round(at.Z, 2);
            b["lookX"] = Math.Round(Math.Sin(bot.ServerPos.Yaw), 3);
            b["lookZ"] = Math.Round(Math.Cos(bot.ServerPos.Yaw), 3);
            b["alive"] = bot.Alive;
            b["active"] = 0;
            ITreeAttribute skin = bot.WatchedAttributes.GetTreeAttribute("skinConfig");
            ITreeAttribute applied = skin == null ? null : skin.GetTreeAttribute("appliedParts");
            if (applied != null) b["skin"] = JToken.Parse(applied.ToJsonToken());
            TickWatch.Part("state panel slots");
            var invj = new JObject();
            if (inv != null)
            {
                var ch = new JArray();
                for (int i = 0; i < 15 && i < inv.Count; i++) AddSlot(ch, inv[i], i);
                invj["character"] = new JObject { ["size"] = 15, ["slots"] = ch };
            }
            var hot = new JArray();
            AddSlot(hot, bot.RightHandItemSlot, 0);         // right hand = the active hotbar slot
            AddSlot(hot, bot.LeftHandItemSlot, 11);         // left hand = the off-hand slot
            invj["hotbar"] = new JObject { ["size"] = 12, ["slots"] = hot };
            var bp = new JArray();
            if (inv != null && inv.Count > 18)
            {
                AddSlot(bp, inv[17], 0);                    // backpacks worn: the bag places of a player's inventory
                AddSlot(bp, inv[18], 1);
            }
            if (packs != null)
            {
                AddSlot(bp, packs[0], 2);
                AddSlot(bp, packs[1], 3);
            }
            if (bag != null)
            {
                for (int i = 0; i < bag.Count; i++) AddSlot(bp, bag[i], 4 + i);     // 0-3 would be the bags themselves
            }
            invj["backpack"] = new JObject { ["size"] = 4 + (bag == null ? 0 : bag.Count), ["slots"] = bp };
            b["inv"] = invj;
            return b;
        }

        // The record of a work file (state.forestry.json, state.production.json) as the body last wrote or read it: the
        // body is their only writer (SaveForest, SaveProduction forget it), and the disk is looked at again every
        // KnownEvery s all the same (28.11, stage Г: 8 of «Проба»'s 10 residents read and parsed theirs every second).
        sealed class KnownFile { internal double At = -1000; internal JObject Value; }
        KnownFile forestKnown, productionKnown;
        const double KnownEvery = 10;

        JObject Known(string path, ref KnownFile k)
        {
            if (k == null) k = new KnownFile();
            if (Seconds - k.At < KnownEvery) return k.Value;
            k.At = Seconds;
            k.Value = null;
            try
            {
                if (!File.Exists(path)) return null;
                using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (var reader = new StreamReader(stream))
                    k.Value = JObject.Parse(reader.ReadToEnd());
            }
            catch (Exception) { k.At = -1000; }       // being written: the next second
            return k.Value;
        }

        /// <summary>A work file was just written: the state reads it afresh.</summary>
        void WorkFileWritten()
        {
            if (forestKnown != null) forestKnown.At = -1000;
            if (productionKnown != null) productionKnown.At = -1000;
        }

        // The panel's record of a slot, kept SlotMemoMs for the same stack in the same place, of the same size and wear
        // (28.11, stage Г: the game's tip, a work item's voxels and the rest, for every slot of every resident every
        // second — 2.7 ms a resident's second on «Проба»; with 3 s, as the game's tip is kept, still 1.3 ms). A stack whose
        // work state changes in place (heat, quench and temper, smithing, shaping: read by heat_orders.py and the panel)
        // is made afresh every time, as before; for the rest only the tip's slow lines (freshness) may be that late.
        sealed class SlotMemo { internal int Size, I, Dur; internal long At; internal string Text; }
        static readonly ConditionalWeakTable<ItemStack, SlotMemo> slotMemos = new ConditionalWeakTable<ItemStack, SlotMemo>();
        const long SlotMemoMs = 10000;

        static readonly string[] InPlaceKeys = { "temperature", "quenchIteration", "temperIteration", "metalworkingstate", "voxels",
            "selectedRecipeId", "powervalue", "durationbonus" };

        /// <summary>A stack whose work state changes while it lies in the same slot (AddMetalwork, AddShaping read it).</summary>
        static bool InPlaceWork(ItemStack st)
        {
            if (st.Attributes == null) return false;
            foreach (string k in InPlaceKeys) if (st.Attributes.HasAttribute(k)) return true;
            return false;
        }

        void AddSlot(JArray arr, ItemSlot slot, int i)
        {
            if (slot == null || slot.Empty) return;
            ItemStack st = slot.Itemstack;
            long now = Environment.TickCount64;
            int dur = st.Attributes == null ? -1 : st.Attributes.GetInt("durability", -1);
            bool changing = InPlaceWork(st);
            if (!changing && slotMemos.TryGetValue(st, out SlotMemo memo) && memo.Size == st.StackSize && memo.I == i && memo.Dur == dur
                && now - memo.At < SlotMemoMs)
            {
                arr.Add(new JRaw(memo.Text));
                return;
            }
            TickWatch.Part("state slot made");
            // Full code with the domain, as AdminLink gives it: the panel looks icons and shapes up by it.
            var j = new JObject { ["i"] = i, ["code"] = st.Collectible.Code.ToString(), ["name"] = st.GetName(), ["n"] = st.StackSize, ["cls"] = st.Class.ToString() };
            int max = st.Collectible.GetMaxDurability(st);
            if (max > 1)
            {
                j["dur"] = st.Collectible.GetRemainingDurability(st);
                j["durMax"] = max;
            }
            try { AddMetalwork(j, st); }
            catch (Exception) { }           // only a tip in the panel: never worth losing the slot over
            string info = PanelItems.Info(slot, sapi.World);       // the game's own tip, as AdminLink gives a player's
            if (!string.IsNullOrEmpty(info)) j["info"] = info;
            AddShaping(j, st);
            string foodVariant = PieVariant(st);
            if (foodVariant != null) j["foodVariant"] = foodVariant;
            arr.Add(j);
            if (!changing) slotMemos.AddOrUpdate(st, new SlotMemo { Size = st.StackSize, I = i, Dur = dur, At = now, Text = j.ToString(Formatting.None) });
            TickWatch.Part("state panel slots");
        }

        /// <summary>
        /// The bot's slot behind a place of its panel record (BotJson): character 0-14 = the clothes of its gear, hotbar
        /// 0 = the right hand and 11 = the left, backpack 0-1 = the backpacks of its gear (17-18), 2-3 = the other two
        /// (packs), 4 on = the bag. Null for a place the bot does not have.
        /// </summary>
        ItemSlot PanelSlot(string inv, int i)
        {
            IInventory gear = GearInventory();
            switch (inv)
            {
                case "character":
                    return gear != null && i >= 0 && i < 15 && i < gear.Count ? gear[i] : null;
                case "hotbar":
                    return i == 0 ? bot.RightHandItemSlot : i == 11 ? bot.LeftHandItemSlot : null;
                case "backpack":
                    if (i == 0 || i == 1) return gear != null && 17 + i < gear.Count ? gear[17 + i] : null;
                    if (i == 2 || i == 3) return packs != null && i - 2 < packs.Count ? packs[i - 2] : null;
                    return bag != null && i >= 4 && i - 4 < bag.Count ? bag[i - 4] : null;
            }
            return null;
        }

        /// <summary>
        /// invmove from={inv,i,code} to={inv,i,code}: the admin panel moves an item between two of the bot's places the
        /// way it moves one in a player's inventory (21.10) — the same PanelItems.Move as AdminLink's, with
        /// the codes the panel saw. A backpack place takes only a backpack, and one taken off must leave the bag room for
        /// what it holds, else nothing is done (the bag would spill on the ground). Then the bag gets its new places and
        /// is saved, the gear goes to the clients, and the state is written before the answer, so the panel sees it.
        /// Answers "moved &lt;moved&gt; &lt;of&gt;" or "swapped"; fails with bad-slot, cannot, changed, empty, same or bag-full.
        /// </summary>
        string PanelMove(JObject o)
        {
            NeedBot();
            JObject f = o["from"] as JObject, t = o["to"] as JObject;
            if (f == null || t == null) throw new TaskFail("bad-args");
            string fInv = (string)f["inv"], tInv = (string)t["inv"];
            int fi = (int?)f["i"] ?? -1, ti = (int?)t["i"] ?? -1;
            ItemSlot from = PanelSlot(fInv, fi), to = PanelSlot(tInv, ti);
            if (from == null || to == null) throw new TaskFail("bad-slot");
            bool fromPack = fInv == "backpack" && fi < 4, toPack = tInv == "backpack" && ti < 4;
            if (fromPack != toPack)
            {
                // Backpacks hold one each: whatever goes into the pack place, the backpack there (if any) comes out.
                ItemSlot place = toPack ? to : from, other = toPack ? from : to;
                if (!other.Empty && !IsBackpack(other.Itemstack)) throw new TaskFail("cannot");
                int places = BagCapacity() + BagSlotsOf(other.Itemstack) - BagSlotsOf(place.Itemstack);
                int used = 0;
                for (int i = 0; i < bag.Count; i++) if (!bag[i].Empty) used++;
                bool intoBag = (fromPack ? tInv : fInv) == "backpack";
                if (intoBag && other.Empty) used++;     // the backpack taken off lies in the bag now
                if (places < bag.Count && used > places) throw new TaskFail("bag-full");
            }
            string what = from.Empty ? "" : from.StackSize + "x " + PanelItems.CodeOf(from);
            string res = PanelItems.Move(sapi.World, from, to, (string)f["code"] ?? "-", (string)t["code"] ?? "-");
            if (!res.StartsWith("ok"))
            {
                // The state written before the refusal too: the panel re-reads it on the answer, so after «changed» it shows
                // the bag as it is now and the next drag works (24.11 «Проба» e293: three drags in a second, each «changed»
                // against the same stale picture while the resident was putting things away).
                WriteState(0);
                throw new TaskFail(res.Substring(res.IndexOf('\t') + 1));
            }
            if (fromPack || toPack) ResizeBag();
            SaveBag();
            if (fInv != "backpack" || tInv != "backpack" || fi < 2 || ti < 2) SyncGear();
            string line = "[ClaudeBot] panel moved " + what + " of " + botName + ": " + fInv + "[" + fi + "] -> " + tInv + "[" + ti + "] ("
                + res.Replace('\t', ' ') + ")";
            sapi.Logger.Audit(line);
            sapi.Logger.Notification(line);
            WriteState(0);
            return res.Substring(3).Replace('\t', ' ');
        }

        /// <summary>
        /// For the item tip in the panel (15.10: see the quenching of items and heads there): how hot the piece
        /// is (temp, °C), the game's quench record of a quenchable piece (quench: times quenched q and tempered t, power
        /// and durability gain, chance to shatter, state settled/quench/temper/overheat, clay coat, the metal's quench and
        /// temper ranges) and the buffs a finished tool took over from its head (buffs: code, stat, multiplier, flat).
        /// The same fields as AdminLink writes for players' items.
        /// </summary>
        void AddMetalwork(JObject j, ItemStack st)
        {
            ITreeAttribute a = st.Attributes;
            if (a == null) return;
            if (a["temperature"] is ITreeAttribute)
            {
                float t = st.Collectible.GetTemperature(sapi.World, st);
                if (t >= 30) j["temp"] = (int)Math.Round(t);
            }
            CollectibleBehaviorQuenchable qb = st.Collectible.GetBehavior<CollectibleBehaviorQuenchable>();
            if (qb != null || a.HasAttribute("quenchIteration") || a.HasAttribute("temperIteration") || a.HasAttribute("powervalue") || a.HasAttribute("durationbonus"))
            {
                var q = new JObject
                {
                    ["q"] = a.GetInt("quenchIteration"), ["t"] = a.GetInt("temperIteration"),
                    ["pow"] = Math.Round(a.GetFloat("powervalue"), 4), ["dur"] = Math.Round(a.GetFloat("durationbonus"), 4),
                    ["st"] = a.GetString("metalworkingstate", "settled")
                };
                if (qb != null) q["shatter"] = Math.Round(qb.GetShatterChance(sapi.World, st), 4);
                if (a.GetBool("clayCovered")) q["clay"] = true;
                int[] r = QuenchRanges(st);
                if (r != null) q["range"] = new JArray(r[0], r[1], r[2], r[3]);
                j["quench"] = q;
            }
            ITreeAttribute buffs = a.GetTreeAttribute("buffs");
            if (buffs == null) return;
            var arr = new JArray();
            for (int i = 0; i < 32; i++)         // the game numbers them 0, 1, 2… (CollectibleBehaviorBuffable)
            {
                ITreeAttribute b = buffs.GetTreeAttribute(i.ToString());
                if (b == null) continue;
                var bj = new JObject { ["code"] = b.GetString("code"), ["stat"] = b.GetString("statcode"), ["mul"] = Math.Round(b.GetFloat("multiplier"), 4) };
                if (b.GetFloat("flatchange") != 0) bj["flat"] = Math.Round(b.GetFloat("flatchange"), 4);
                if (b.GetInt("durability") > 0) bj["left"] = b.GetInt("durability");
                arr.Add(bj);
            }
            if (arr.Count > 0) j["buffs"] = arr;
        }

        static JToken SlotJson(ItemSlot slot)
        {
            if (slot == null || slot.Empty) return null;
            ItemStack st = slot.Itemstack;
            string s = CodeOf(st) + (st.StackSize > 1 ? " x" + st.StackSize : "");
            int max = st.Collectible.GetMaxDurability(st);
            if (max > 1) s += " (" + st.Collectible.GetRemainingDurability(st) + "/" + max + ")";
            return s;
        }

        static JObject StackJson(ItemStack st, int slot)
        {
            var j = new JObject { ["slot"] = slot, ["code"] = CodeOf(st), ["n"] = st.StackSize };
            int max = st.Collectible.GetMaxDurability(st);
            if (max > 1)
            {
                j["dur"] = st.Collectible.GetRemainingDurability(st);
                j["durMax"] = max;
            }
            // A bush cutting's traits (its bush's, the game's tooltip tells them): cuttings of one kind told apart in the bag
            // (21.10 20:43 e430: Клод «различить черенки ежевики в сумке не могу» and dropped the good one with the bad).
            string traits = st.Attributes == null ? null : st.Attributes.GetString("traits", null);
            if (!string.IsNullOrEmpty(traits)) j["traits"] = new JArray(traits.Split(','));
            FoodInfo.Add(j, st);        // a meal's servings and seal, a food's freshness (Crocks.cs; foodbudget.py)
            return j;
        }

        JArray ItemsJson(Vec3d around, float range)
        {
            var arr = new JArray();
            Entity[] found = sapi.World.GetEntitiesAround(around, range, range / 2, e => e is EntityItem && e.Alive);
            foreach (Entity e in found)
            {
                ItemStack st = ((EntityItem)e).Itemstack;
                if (st == null) continue;
                arr.Add(new JObject { ["id"] = e.EntityId, ["code"] = CodeOf(st), ["n"] = st.StackSize, ["pos"] = Arr(e.ServerPos.XYZ) });
                if (arr.Count >= 30) break;
            }
            return arr;
        }
    }
}
