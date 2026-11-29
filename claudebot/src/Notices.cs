using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>
    /// What a resident with a soul notices (20.10.2026, docs/soul.md §2, §5: «заметное вокруг: подошёл человек, зверь рядом,
    /// торговец, что-то сломали или поставили рядом, пожар»): events {"type": "notice", "kind": "notice", "what": …} in
    /// events.jsonl, so the soul wakes for a moment, not for every block:
    ///   broke / placed — a player broke or placed a block within 16 m (by, code, pos, d; seen: in plain sight, else only
    ///     heard); grass and such are not news;
    ///   creature — an animal or a hostile one comes into sight within 24 m (code, name, id, pos, d, n of them there;
    ///     hostile): one not in sight at the last look (~5 s before), an animal once in 5 min, its kind once a minute — a
    ///     flock in its pen stays quiet;
    ///   trader — a trader comes into sight (not in sight at the last look; once in 10 min each);
    ///   fire — a fire comes into sight (a wildfire: once in 5 min a place; a lit firepit, forge, kiln: once in 30 min);
    ///   item — a thing dropped within 8 m, not by the bot itself nor of its own work (by: who threw it, if known; code,
    ///     count, pos, d);
    ///   arrive — a player comes within 12 m by their own steps (not the bot walking up to them) after being away (over
    ///     32 m, or out of the game) for 10 min or more (by, pos, d, away: minutes, held); none in the first 3 min of the
    ///     server or of the bot's body in the world.
    /// Every entry catches its own faults (Senses.cs SenseFail): one bot's never stops the others'.
    /// One of a kind (a player's breaking, a player's placing, the things dropped) at most every 30 s (20 s for items): the
    /// first at once, those in between told in one at the end with more: N. Over all, at most 8 notices a minute
    /// (dropped: N on the next one).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double NoticeBlockR = 16, NoticeCreatureR = 24, NoticeItemR = 8, ArriveR = 12, AwayR = 32;
        const double AwayMin = 600, CreatureAgain = 300, CreatureKindAgain = 60, TraderAgain = 600;
        const double WildfireAgain = 300, FireAgain = 1800;
        const int NoticesPerMinute = 8;

        class NoticeGate
        {
            public double Last = -1e9, Every;
            public int Pending;
            public JObject Ev;
        }

        class Away
        {
            public bool Near, Returning;
            public double Since, ReturningAt, AwayFor;
            public double ByPlayer, ByBot;      // how much of the way between them each one's own steps made, while coming near
            public Vec3d LastP, LastB;          // where the player and the bot were a second ago (null: the player just came)
        }

        const double ArriveQuiet = 180;         // no arrivals in the first 3 min of the server or of the bot's body in the world
        Entity arrivalBody;
        double bodySince;

        readonly Dictionary<string, NoticeGate> noticeGates = new Dictionary<string, NoticeGate>();
        readonly Dictionary<string, double> noticedAt = new Dictionary<string, double>();     // a creature, trader, fire, kind: when told
        readonly Queue<double> noticeTimes = new Queue<double>();
        readonly List<JObject> lastNotices = new List<JObject>();
        readonly Dictionary<string, Away> away = new Dictionary<string, Away>(StringComparer.OrdinalIgnoreCase);
        readonly List<object[]> droppedNear = new List<object[]>();        // {when, EntityItem, Vec3d where it appeared}
        readonly List<KeyValuePair<double, BlockPos>> brokeNear = new List<KeyValuePair<double, BlockPos>>();
        HashSet<string> firesInSight = new HashSet<string>();             // seen at the last look: not news again
        HashSet<long> beingsInSight = new HashSet<long>();
        int noticesDropped, noticesTold;

        JObject NoticeEv(string what)
        {
            JObject e = Ev("notice");
            e["kind"] = "notice";
            e["what"] = what;
            return e;
        }

        /// <summary>A notice for the soul: at most NoticesPerMinute a minute.</summary>
        void Notice(JObject e)
        {
            while (noticeTimes.Count > 0 && Seconds - noticeTimes.Peek() > 60) noticeTimes.Dequeue();
            if (noticeTimes.Count >= NoticesPerMinute)
            {
                noticesDropped++;
                return;
            }
            noticeTimes.Enqueue(Seconds);
            if (noticesDropped > 0)
            {
                e["dropped"] = noticesDropped;
                noticesDropped = 0;
            }
            Emit(e);
            noticesTold++;
            lastNotices.Add(e);
            while (lastNotices.Count > 8) lastNotices.RemoveAt(0);
        }

        /// <summary>One notice of a kind every `every` s: the first at once, the ones in between told in one later (more: N).</summary>
        void Gated(string key, double every, JObject e)
        {
            NoticeGate g;
            if (!noticeGates.TryGetValue(key, out g)) noticeGates[key] = g = new NoticeGate();
            g.Every = every;
            if (Seconds - g.Last >= every)
            {
                g.Last = Seconds;
                g.Pending = 0;
                g.Ev = null;
                Notice(e);
                return;
            }
            g.Pending++;
            g.Ev = e;
        }

        /// <summary>Whether a key (a creature, a fire…) was told within `every` s; if not, it is marked told now.</summary>
        bool Fresh(string key, double every)
        {
            double at;
            if (noticedAt.TryGetValue(key, out at) && Seconds - at < every) return false;
            noticedAt[key] = Seconds;
            return true;
        }

        /// <summary>Every second, for a soul: the gathered notices due, players arriving, things dropped near.</summary>
        void NoticeTick()
        {
            GatesTick();
            if (noticedAt.Count > 400)
            {
                var stale = new List<string>();
                foreach (KeyValuePair<string, double> kv in noticedAt) if (Seconds - kv.Value > FireAgain) stale.Add(kv.Key);
                foreach (string k in stale) noticedAt.Remove(k);
            }
            brokeNear.RemoveAll(b => Seconds - b.Key > 5);
            ArrivalsTick();
            DroppedTick();
        }

        /// <summary>The gathered notices due (more: N), and gates quiet for an hour forgotten.</summary>
        void GatesTick()
        {
            List<string> old = null;
            foreach (KeyValuePair<string, NoticeGate> kv in noticeGates)
            {
                NoticeGate g = kv.Value;
                if (g.Pending > 0 && Seconds - g.Last >= g.Every)
                {
                    g.Ev["more"] = g.Pending;
                    g.Last = Seconds;
                    g.Pending = 0;
                    JObject e = g.Ev;
                    g.Ev = null;
                    Notice(e);
                }
                else if (g.Pending == 0 && Seconds - g.Last > 3600) (old ?? (old = new List<string>())).Add(kv.Key);
            }
            if (old != null) foreach (string k in old) noticeGates.Remove(k);
        }

        // ---- a player breaks or places a block near ----

        /// <summary>
        /// A player broke (what=broke: the block that was there) or placed (what=placed) a block (Manager's events). A soul
        /// within 16 m notices it as ever (by, seen: in plain sight, else only heard). A resident of the village it happened
        /// in (place: StoreJournal.cs PlaceAt — the census's circles, the village's zones, its player members' claims)
        /// hears of it soul or not, near or far (village: its name); a far one does not know who (no by, far: true) — only
        /// what changed and where, as one finds a wall gone. held: what a broken store held (it fell out).
        /// </summary>
        internal void PlayerChangedBlock(string by, string what, Block block, BlockPos pos, StoreCensus.PlaceHit place = null, string held = null)
        {
            try
            {
                if (bot == null || !bot.Alive || by == null || block == null || block.Code == null || block.Id == 0 || pos == null) return;
                bool member = place != null && place.Has(JournalId);
                if (!SoulOn && !member) return;
                Vec3d eye = EyeAt(bot.ServerPos.XYZ);
                double d = eye.DistanceTo(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5);
                bool near = d <= NoticeBlockR;
                if (!near && !member) return;
                if (near && what == "broke") brokeNear.Add(new KeyValuePair<double, BlockPos>(Seconds, pos.Copy()));
                if (block.Replaceable >= 6000 && held == null) return;          // grass, flowers, snow: not news
                JObject e = NoticeEv(what);
                e["code"] = block.Code.ToShortString();
                e["pos"] = Arr(pos);
                e["d"] = Math.Round(d, 1);
                if (member) e["village"] = place.Name;
                if (near)
                {
                    e["by"] = by;
                    int rays = 0;
                    bool seen = CellSeen(eye, pos, ref rays);
                    e["seen"] = seen;
                    // A wary village (Wary.cs): one no member of it breaking its buildings before its resident's eyes.
                    if (seen && what == "broke" && member && !place.Players.Contains(by) && WaryRules.On) WaryBroke(by, block, held != null);
                    if (seen && held != null) e["held"] = held;         // what spilled, only to who can see it lie there (22.11)
                    if (held != null) Notice(e);            // a store broken: never folded into «more»
                    else Gated(what + ":" + by, 30, e);
                }
                else
                {
                    e["seen"] = false;
                    e["far"] = true;
                    if (held != null) Notice(e);
                    else Gated("village-" + what, 60, e);
                }
            }
            catch (Exception ex)
            {
                SenseFail("notice " + what, ex);                // never past this bot: the game's event goes on to the others
            }
        }

        // ---- things dropped near ----

        /// <summary>A thing appeared in the world (Manager, OnEntitySpawn): looked at a moment later, once it is known who threw it.</summary>
        internal void ThingAppeared(EntityItem e)
        {
            try
            {
                if (bot == null || !bot.Alive || e == null || !soulOn) return;
                if (e.ServerPos.DistanceTo(bot.ServerPos.XYZ) > NoticeItemR + 4) return;
                if (droppedNear.Count >= 40) return;
                droppedNear.Add(new object[] { Seconds, e, e.ServerPos.XYZ });
            }
            catch (Exception ex)
            {
                SenseFail("notice item", ex);
            }
        }

        void DroppedTick()
        {
            if (droppedNear.Count == 0) return;
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            for (int i = droppedNear.Count - 1; i >= 0; i--)
            {
                object[] it = droppedNear[i];
                if (Seconds - (double)it[0] < 0.6) continue;
                droppedNear.RemoveAt(i);
                var item = (EntityItem)it[1];
                var at = (Vec3d)it[2];
                ItemStack st = item.Itemstack;
                if (st == null || st.Collectible == null) continue;
                double d = eye.DistanceTo(item.Alive ? item.ServerPos.XYZ : at);
                if (d > NoticeItemR) continue;
                string by = DroppedBy(item, at);
                if (by == botName) continue;                                    // its own
                if (by == null)
                {
                    if (job != null) continue;                                  // the drops of its own work
                    bool broken = false;                                        // what fell out of a block a player broke
                    foreach (KeyValuePair<double, BlockPos> b in brokeNear)
                        if (Math.Abs(b.Value.X + 0.5 - at.X) < 1.6 && Math.Abs(b.Value.Y + 0.5 - at.Y) < 1.6 && Math.Abs(b.Value.Z + 0.5 - at.Z) < 1.6) broken = true;
                    if (broken) continue;
                }
                JObject e = NoticeEv("item");
                if (by != null) e["by"] = by;
                e["code"] = CodeOf(st);
                e["count"] = st.StackSize;
                e["pos"] = Arr(item.Alive ? item.ServerPos.XYZ : at);
                e["d"] = Math.Round(d, 1);
                Gated("item", 20, e);
            }
        }

        /// <summary>Who threw a thing: the player the game marks on it, else a player or a bot right at the spot it appeared.</summary>
        string DroppedBy(EntityItem item, Vec3d at)
        {
            string uid = item.ByPlayerUid;
            if (!string.IsNullOrEmpty(uid))
            {
                IPlayer pl = sapi.World.PlayerByUid(uid);
                if (pl != null) return pl.PlayerName;
            }
            string best = null;
            double bd = 2.5;
            if (mgr != null)
            {
                foreach (ClaudeBotSystem b in mgr.Bots)
                {
                    if (b.bot == null || !b.bot.Alive) continue;
                    double d = b.bot.ServerPos.XYZ.AddCopy(0, 1, 0).DistanceTo(at);
                    if (d < bd) { bd = d; best = b.botName; }
                }
            }
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p.Entity == null) continue;
                double d = p.Entity.ServerPos.XYZ.AddCopy(0, 1, 0).DistanceTo(at);
                if (d < bd) { bd = d; best = p.PlayerName; }
            }
            return best;
        }

        // ---- players arriving ----

        /// <summary>A player came into the game: away till now (an arrival near the bot is news).</summary>
        void ArrivedInGame(IServerPlayer p)
        {
            if (p == null) return;
            away[p.PlayerName] = new Away { Near = false, Since = Seconds - 2 * AwayMin };
        }

        /// <summary>
        /// A player who was away (over 32 m, or out of the game) 10 min and more comes within 12 m by their own steps —
        /// not the bot walking up to them (whose steps made more of the way, each second); none in the first 3 min of the
        /// server or of the bot's body in the world (a restart: everybody «arrives»).
        /// </summary>
        void ArrivalsTick()
        {
            if (bot != arrivalBody)
            {
                arrivalBody = bot;
                bodySince = Seconds;
            }
            bool quiet = Seconds < ArriveQuiet || Seconds - bodySince < ArriveQuiet;
            Vec3d me = bot.ServerPos.XYZ;
            foreach (IPlayer ip in sapi.World.AllOnlinePlayers)
            {
                var p = ip as IServerPlayer;
                if (p == null || p.Entity == null || p.ConnectionState != EnumClientState.Playing) continue;
                if (p.WorldData != null && p.WorldData.CurrentGameMode == EnumGameMode.Spectator) continue;
                Vec3d pp = p.Entity.ServerPos.XYZ;
                double d = pp.DistanceTo(me);
                Away a;
                if (!away.TryGetValue(p.PlayerName, out a))
                {
                    // First seen by this soul: near now — no news; far — away since now.
                    away[p.PlayerName] = a = new Away { Near = d <= AwayR, Since = Seconds, LastP = pp, LastB = me };
                }
                // This second's closing in: by the player's steps (the bot left where it was), then by the bot's. A player
                // just come into the game counts as their own coming.
                double byPlayer = 1, byBot = 0;
                if (a.LastP != null && a.LastB != null)
                {
                    double before = a.LastP.DistanceTo(a.LastB), mid = pp.DistanceTo(a.LastB);
                    byPlayer = before - mid;
                    byBot = mid - d;
                }
                a.LastP = pp;
                a.LastB = me;
                if (d > AwayR)
                {
                    if (a.Near)
                    {
                        a.Near = false;
                        a.Since = Seconds;
                    }
                    a.Returning = false;
                    continue;
                }
                if (!a.Near)
                {
                    a.Near = true;
                    a.AwayFor = Seconds - a.Since;
                    a.Returning = !quiet && a.AwayFor >= AwayMin;
                    a.ReturningAt = Seconds;
                    a.ByPlayer = a.ByBot = 0;
                }
                if (!a.Returning) continue;
                a.ByPlayer += byPlayer;
                a.ByBot += byBot;
                if (quiet || Seconds - a.ReturningAt > 180)
                {
                    a.Returning = false;            // stayed about, never came up: no arrival
                    continue;
                }
                if (d > ArriveR) continue;
                a.Returning = false;
                if (a.ByPlayer <= a.ByBot) continue;    // the bot went up to them: its own meeting, not their arrival
                JObject e = NoticeEv("arrive");
                e["by"] = p.PlayerName;
                e["pos"] = Arr(p.Entity.ServerPos.XYZ);
                e["d"] = Math.Round(d, 1);
                e["away"] = (int)Math.Round(a.AwayFor / 60);
                string held = CodeOf(p.Entity.RightHandItemSlot);
                if (held != null) e["held"] = held;
                Notice(e);
            }
        }

        // ---- what comes into sight ----

        /// <summary>From a look round (Eyes.cs): creatures near, traders, fire that came into sight.</summary>
        void NoticeSeen(List<Seen> seen)
        {
            var fires = new HashSet<string>();
            var beings = new HashSet<long>();
            foreach (Seen s in seen)
            {
                Glimpse g = s.Rep;
                if (s.Kind == "entity" && g.D <= NoticeCreatureR)
                {
                    // Come into sight: not in sight at the last look, and not told of in 5 min (a flock in a pen stays quiet).
                    bool fresh = false;
                    foreach (Glimpse m in s.M)
                    {
                        if (m.Ent == null || m.D > NoticeCreatureR) continue;
                        beings.Add(m.Ent.EntityId);
                        if (beingsInSight.Contains(m.Ent.EntityId)) continue;
                        if (Fresh("ent:" + m.Ent.EntityId, CreatureAgain)) fresh = true;
                    }
                    if (!fresh || !Fresh("kind:" + s.What, CreatureKindAgain)) continue;
                    JObject e = NoticeEv("creature");
                    e["code"] = s.What;
                    if (!string.IsNullOrEmpty(s.Name)) e["name"] = s.Name;
                    e["id"] = g.Ent.EntityId;
                    e["pos"] = Arr(g.Ent.ServerPos.XYZ);
                    e["d"] = Math.Round(g.D, 1);
                    if (s.Count > 1) e["n"] = s.Count;
                    if (s.Extra == "hostile") e["hostile"] = true;
                    Notice(e);
                }
                else if (s.Kind == "trader")
                {
                    beings.Add(g.Ent.EntityId);
                    if (beingsInSight.Contains(g.Ent.EntityId) || !Fresh("ent:" + g.Ent.EntityId, TraderAgain)) continue;
                    JObject e = NoticeEv("trader");
                    e["code"] = s.What;
                    if (!string.IsNullOrEmpty(s.Name)) e["name"] = s.Name;
                    e["id"] = g.Ent.EntityId;
                    e["pos"] = Arr(g.Ent.ServerPos.XYZ);
                    e["d"] = Math.Round(g.D, 1);
                    Notice(e);
                }
                else if (s.Group == "fire" || s.Group == "firelit")
                {
                    string key = "fire:" + g.Cell.X + "," + g.Cell.Y + "," + g.Cell.Z;
                    fires.Add(key);
                    if (firesInSight.Contains(key)) continue;                   // in sight already the last time
                    if (!Fresh(key, s.Group == "fire" ? WildfireAgain : FireAgain)) continue;
                    JObject e = NoticeEv("fire");
                    e["code"] = s.What;
                    e["pos"] = Arr(g.Cell);
                    e["d"] = Math.Round(g.D, 1);
                    if (s.Extra != null) e["state"] = s.Extra;
                    Notice(e);
                }
            }
            firesInSight = fires;
            beingsInSight = beings;
        }

        /// <summary>For the senses order: what the notices did lately.</summary>
        string NoticesText()
        {
            var sb = new StringBuilder();
            sb.Append("notices: ").Append(soulOn ? "on" : "off (soul off)").Append(", told ").Append(noticesTold)
              .Append(", in the last minute ").Append(noticeTimes.Count).Append(" of ").Append(NoticesPerMinute)
              .Append(noticesDropped > 0 ? ", " + noticesDropped + " dropped (too many)" : "");
            int pending = 0;
            foreach (NoticeGate g in noticeGates.Values) pending += g.Pending;
            if (pending > 0) sb.Append(", ").Append(pending).Append(" waiting to be told together");
            if (droppedNear.Count > 0) sb.Append(", ").Append(droppedNear.Count).Append(" things dropped being looked at");
            sb.Append('\n');
            foreach (KeyValuePair<string, Away> kv in away)
                sb.Append("  ").Append(kv.Key).Append(kv.Value.Near ? ": near" : ": away " + (int)((Seconds - kv.Value.Since) / 60) + " min")
                  .Append(kv.Value.Returning ? ", coming back" : "").Append('\n');
            foreach (JObject e in lastNotices) sb.Append("  ").Append(e.ToString(Formatting.None)).Append('\n');
            return sb.ToString();
        }
    }
}
