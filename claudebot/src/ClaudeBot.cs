using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using Newtonsoft.Json;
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
    /// <summary>A task step that cannot go on; the message is what Claude reads.</summary>
    public class TaskFail : Exception
    {
        public TaskFail(string msg) : base(msg) { }

        /// <summary>With the reason its failed event gets instead of one read from its words (a chain: its failing step's, Seq.cs).</summary>
        public TaskFail(string msg, string reason) : base(msg) { Reason = reason; }

        public string Reason;
    }

    /// <summary>One order being carried out: a coroutine of skill steps (see Jobs.cs).</summary>
    public class BotJob
    {
        public string Id, Verb, Status = "";
        public JObject Args;
        public JObject Orig;            // the order as given (the skill writes its own progress into Args): to take it up again
        public IEnumerator<object> Steps;
        public double WaitUntil;
        public bool Started;
    }

    /// <summary>
    /// Server-only companion: drives one vanilla `playerbot` entity like a player, so clients need nothing.
    /// There may be any number of them (BotManager keeps the list); Claude or a small agent is each one's will,
    /// this mod its hands and senses:
    ///  - orders come as JSON files in its "in" folder (written by claudebot/ctl.py --bot N);
    ///  - everything the bot hears and does goes to its events file (its brain watches it);
    ///  - its state file is rewritten every second with the bot, players and items around it.
    /// Bot N has claudebots/N/in/, events.jsonl, state.json, plans/ — bot 1 too (28.11; its files of old at the data
    /// folder's root are moved there once, BotManager.MoveFirstBotFiles).
    /// The bot keeps its chunk column loaded and stays active with nobody around, so it can finish its work.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        public const string Version = "0.3.0";   // 0.3.0 (10.11): AdminLink and ClaudeBuilder are part of this mod

        ICoreServerAPI sapi;
        BotManager mgr;
        BotDef def;
        string inDir, eventsPath, statePath, memoryKey;
        EntityPlayerBot bot;
        long botId = -1;
        string botName = "Клод";
        Vec3d lastPos;                      // where the bot was last seen (kept in the savegame)
        BotJob job;
        readonly List<BotJob> queue = new List<BotJob>();
        long eventSeq;
        string talkPartner;                 // player the bot talked to last, and when (ms)
        long talkPartnerMs;
        bool partnerPanel;                  // talkPartner's last line came from the admin panel (they may be out of the game)
        bool partnerPublic;                 // talkPartner's last line came in the general chat: answers go back there
        ClaudeBotSystem partnerBot;         // the bot that spoke to it last (privately, or aloud naming it), and when (ms)
        long partnerBotMs;

        /// <summary>Sets the bot up once the savegame is loaded (the manager calls it, also for a bot created later).</summary>
        internal void Init(ICoreServerAPI api, BotDef d, BotManager m)
        {
            sapi = api;
            def = d;
            mgr = m;
            string dir = Path.Combine(GamePaths.DataPath, "claudebots", d.Id.ToString());
            inDir = Path.Combine(dir, "in");
            eventsPath = Path.Combine(dir, "events.jsonl");
            statePath = Path.Combine(dir, "state.json");
            memoryKey = "claudebot-" + d.Id;
            Directory.CreateDirectory(inDir);
            RotateEvents();
            // Orders written while the server was down are stale: dropped, each with a word of it (14.10: four bots'
            // routines waited hours for orders written as the server went down and cleared here without a word —
            // «итог не пришёл» every five seconds, road 607 stood).
            foreach (string f in Directory.GetFiles(inDir))
            {
                try
                {
                    var o = JObject.Parse(File.ReadAllText(f));
                    string sid = (string)o["id"];
                    if (!string.IsNullOrEmpty(sid))
                    {
                        JObject e = TaskEv(sid, (string)o["do"] ?? "?", "failed",
                            "dropped: the order came while the server was down or stopping; give it again if it is still wanted");
                        e["t"] = Math.Round(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0, 2);
                        File.AppendAllText(eventsPath, e.ToString(Formatting.None) + "\n");
                    }
                }
                catch { }
                try { File.Delete(f); } catch { }
            }
            if (d.Name != null) botName = d.Name;
            LoadMemory();
            def.Name = botName;
            if (sapi.Server.CurrentRunPhase == EnumServerRunPhase.RunGame) WorldRuns(true);
            Log("bot " + d.Id + " " + botName + ", orders from " + inDir);
        }

        /// <summary>The server runs (or the bot was just created on a running server).</summary>
        internal void WorldRuns(bool created)
        {
            if (lastPos != null && !def.Dead) KeepChunksAround(lastPos);     // a dead body holds no world (Permadeath.cs)
            Emit(Ev("bot", "msg", created ? "bot " + def.Id + " " + botName + " created, mod " + Version : "server started, mod " + Version));
            // The work the server stopped in the middle of (a restart, an update): its end, so the one who gave it (an
            // agent, a village's routine, a session) hears of it and may give it again, rather than wait for the next wake.
            if (!created && interruptedJob != null)
            {
                Emit(TaskEv((string)interruptedJob["id"], (string)interruptedJob["do"] ?? "?", "failed",
                    "interrupted: the server restarted while I was at it (give it again if it is still wanted)"));
                interruptedJob = null;
            }
            if (!created && interruptedQueued != null)
            {
                foreach (JToken t in interruptedQueued)
                    if (t is JObject q && !string.IsNullOrEmpty((string)q["id"]))
                        Emit(TaskEv((string)q["id"], (string)q["do"] ?? "?", "failed",
                            "interrupted: the server restarted before I began it (give it again if it is still wanted)"));
                interruptedQueued = null;
            }
        }

        JObject interruptedJob;     // the job running at the last save before the server stopped (its memory)
        JArray interruptedQueued;   // the jobs waiting their turn at that save

        // ---- what the manager calls ----

        internal BotDef Def => def;
        internal string InDir => inDir;
        internal string EventsPath => eventsPath;
        internal string StatePath => statePath;
        internal string MemoryKey => memoryKey;
        internal bool InWorld => bot != null && bot.Alive;
        internal bool EverSpawned => botId >= 0;
        internal BotJob JobNow => job;
        internal void TickOrders(float dt) => PollOrders(dt);
        internal void TickJobs(float dt)
        {
            TickWatch.Part("life before jobs");
            LifeBeforeJobs();       // work stops a stroll (Idle.cs)
            TickJob(dt);
            TickWatch.Part("working hand");
            // A worm grunter, a crowbar, a hacking spear never stays in the working hand: the body's every tick would throw
            // (Items.cs PlayerOnlyInHand) — whatever put it there (a fetch, a take, things given back).
            try { KeepWorkingHandSafe(); }
            catch (Exception e) { SenseFail("working hand", e); }
        }
        internal void TickPhysics(float dt)
        {
            bodyTime += Math.Min(dt, 0.4f);     // the body's time (Body.cs BodySeconds)
            if (dt > 0.5f) lateTickAt = Seconds;
            TickWatch.Part("late walker guard");
            LateTickWalkerGuard();  // the game's walker does not give up for late ticks while the body goes (Body.cs)
            DebugLag();             // a test's overloaded server (Jobs.cs debuglag)
            TickWatch.Part("drop, edge, backstep");
            DropStraight();         // off an edge: down into the next cell, not on over the lower ones (Movement.cs)
            if (fight != null && bot != null && bot.Alive) EdgeGuard();
            if (bot != null && bot.Alive && bot.IsTracked != 0) GuardCombatBackstep();
            TickWatch.Part("body physics");
            BotPhysics(dt);         // the guards before each of its steps too
            if (job != null && bot != null && bot.Alive) EdgeGuard();   // every tick, not only the job's 50 ms: the walker sets the controls each tick
        }
        internal void TickSecond(float dt)
        {
            TickWatch.Part("senses");
            SensesTick();         // senses{} and sight[] every ~5 s, a soul's notices (Senses.cs, Eyes.cs, Notices.cs)
            TickWatch.Part("state");
            WriteState(dt);
            TickWatch.Part("hunger, deals, talk");
            HungerTick(dt);
            DealsTick();
            TabTalkTick();
            TickWatch.Part("torch, ores, traders");
            TorchTick();          // a lit torch in the hand where it is dark (Night.cs)
            OreTick();            // bits of ore on the ground seen in passing, remembered (Ores.cs)
            TradersTick();        // a trader near seen in passing, its goods remembered (Traders.cs)
            TickWatch.Part("stuck");
            StuckTick();          // standing still with its walks failing: "stuck" in the state (Stuck.cs)
            TickWatch.Part("door debt");
            try { DoorDebtTick(); }   // doors it left open: shut in passing or walked back to (DoorDebt.cs)
            catch (Exception e) { Log("door debt: " + e.Message); }
        }
        internal bool Claims(Entity e) => IsOurs(e);
        internal void EntityAppears(Entity e) => OnEntityAppears(e);
        internal void EntityGone(Entity e, EntityDespawnData why) => OnEntityGone(e, why);
        internal void EntityDied(Entity e, DamageSource src) => OnEntityDeath(e, src);
        internal void Save() => SaveMemory();
        internal void Stop(string why) => StopAll(why);
        internal void LifeChanged()             // its zone or strolling changed: starts afresh (Idle.cs)
        {
            StopStroll();
            outsideSince = homeNext = 0;
            strollNext = 0;
        }
        internal bool KeepsOff(Entity item, ClaudeBotSystem asker) => LeftAlone(item) && !GaveTo(item, asker);
        internal bool Gives(Entity item, ClaudeBotSystem to) => GaveTo(item, to);
        internal string RemoveBody() => Despawn(false);        // leaving the list for good: its things on the ground
        internal string SetName(string name) => Rename(name);
        internal double DistanceTo(Entity e) => bot == null ? double.MaxValue : e.ServerPos.DistanceTo(bot.ServerPos.XYZ);
        internal void LoadAroundLastPos()
        {
            if (lastPos != null) LoadArea((int)lastPos.X - 32, (int)lastPos.Z - 32, (int)lastPos.X + 32, (int)lastPos.Z + 32);
        }

        /// <summary>The bot leaves the list: lets go of the world it kept loaded.</summary>
        internal void Shutdown()
        {
            StopAll("the bot was removed");
            ordersIn?.Dispose();
            ordersIn = null;
            foreach (long key in new List<long>(kept.Keys)) if (mgr.Let(key, this)) ReleaseColumn(key);
            kept.Clear();
            Emit(Ev("bot", "msg", "bot " + def.Id + " " + botName + " removed from the list"));
        }

        /// <summary>A path relative to the data folder, with forward slashes (for bots.json).</summary>
        internal string Rel(string path) => path.Substring(GamePaths.DataPath.Length).TrimStart('\\', '/').Replace('\\', '/');

        /// <summary>
        /// Whether a chat word calls this bot: its name in any case, or one of its aliases (the list's "aliases", set by
        /// a set order); bot 1 also answers to Claude, as players write it ("Клауд").
        /// </summary>
        internal bool AnswersTo(string word)
        {
            if (IsCalled(BotManager.Low(word))) return true;
            // Another bot's own name as it is is that bot's, not a case of mine: «Велимира» is not Велимир (Manager.cs).
            if (mgr != null && mgr.IsOthersExactName(word, this)) return false;
            if (BotManager.IsNameForm(word, botName)) return true;
            if (def.Aliases != null)
            {
                foreach (string a in def.Aliases) if (BotManager.IsNameForm(word, a)) return true;
            }
            return false;
        }

        // How long a player's lines without a name still go to the bot they talked with last (BotManager.Addressees):
        // a talk goes on with pauses, and the next rule (the bot nearest to the player) knows nothing of it.
        const long TalkMemoryMs = 900000;

        internal bool TalksWith(string player, out long at)
        {
            at = talkPartnerMs;
            return talkPartner == player && talkPartnerMs != talkMaybeMs && sapi.World.ElapsedMilliseconds - talkPartnerMs < TalkMemoryMs;
        }

        long talkMaybeMs = -1;              // talkPartnerMs was set by a «maybe yours» line only: not a talk with them (TalksWith)

        /// <summary>
        /// Whether a word (lower case) is this bot's name as it is, not in another case: its name or an alias.
        /// A line calls the bot so ("Тихон, …", "…, Аве!"); "Тихону" only speaks of it.
        /// </summary>
        internal bool IsCalled(string w)
        {
            w = w.TrimStart('@');
            if (w == BotManager.Low(botName)) return true;
            if (def.Aliases != null)
            {
                foreach (string a in def.Aliases) if (w == BotManager.Low(a)) return true;
            }
            return false;
        }

        /// <summary>Its name and aliases as they are, lower case (BotManager.IsOthersExactName).</summary>
        internal string[] ExactNames()
        {
            var list = new List<string> { BotManager.Low(botName) };
            if (def?.Aliases != null) foreach (string a in def.Aliases) list.Add(BotManager.Low(a));
            return list.ToArray();
        }

        /// <summary>The Russian word as the bot's sex wants it: G("пришёл", "пришла").</summary>
        internal string G(string he, string she) => def != null && def.Female ? she : he;

        /// <summary>The name of the bot whose body this is, or null.</summary>
        string NameOfBot(Entity e)
        {
            if (mgr == null || e == null) return null;
            foreach (ClaudeBotSystem b in mgr.Bots) if (b.bot == e) return b.botName;
            return null;
        }

        void Log(string s) => sapi.Logger.Notification("[ClaudeBot] " + (def != null ? botName + ": " : "") + s);

        // ---- memory kept in the savegame ----

        void LoadMemory()
        {
            try
            {
                byte[] data = sapi.WorldManager.SaveGame.GetData(memoryKey);
                // Bot 1 kept its memory under «claudebot» till 28.11: read once from there, saved under claudebot-1 since.
                if (data == null && def.Id == 1 && (data = sapi.WorldManager.SaveGame.GetData("claudebot")) != null) oldMemoryKey = true;
                if (data == null) return;
                JObject m = JObject.Parse(Encoding.UTF8.GetString(data));
                botId = (long?)m["botId"] ?? -1;
                botName = (string)m["name"] ?? botName;
                if (m["pos"] is JArray p) lastPos = new Vec3d((double)p[0], (double)p[1], (double)p[2]);
                LoadTrade(m);
                keptThings = m["kept"] as JObject;      // its things while it is out of the world
                interruptedJob = m["job"] as JObject;   // working when the server stopped
                interruptedQueued = m["queued"] as JArray;  // waiting its turn then
                LoadDoorDebt(m);                        // doors left open when the server stopped (DoorDebt.cs)
                Log("memory: bot " + botId + " at " + lastPos);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot read memory: " + e.Message);
            }
        }

        void SaveMemory()
        {
            if (bot != null && bot.Alive) lastPos = bot.ServerPos.XYZ;
            var m = new JObject { ["botId"] = botId, ["name"] = botName };
            if (lastPos != null) m["pos"] = new JArray(lastPos.X, lastPos.Y, lastPos.Z);
            SaveTrade(m);
            if (keptThings != null) m["kept"] = keptThings;
            SaveDoorDebt(m);                            // the doors it owes (DoorDebt.cs)
            // The work in hand at this save: at the last one (the server stopping) it is the work a restart breaks off.
            if (job != null && job.Id != null && !job.Id.StartsWith("idle", StringComparison.Ordinal))
                m["job"] = new JObject { ["id"] = job.Id, ["do"] = job.Verb };
            // And the work waiting its turn (queue=true, a paused one): a restart breaks it off too, unbegun.
            var queued = new JArray();
            foreach (BotJob q in queue)
                if (q.Id != null && !q.Id.StartsWith("idle", StringComparison.Ordinal) && (job == null || q.Id != job.Id))
                    queued.Add(new JObject { ["id"] = q.Id, ["do"] = q.Verb });
            if (queued.Count > 0) m["queued"] = queued;
            sapi.WorldManager.SaveGame.StoreData(memoryKey, Encoding.UTF8.GetBytes(m.ToString(Formatting.None)));
            if (oldMemoryKey) { sapi.WorldManager.SaveGame.StoreData("claudebot", (byte[])null); oldMemoryKey = false; }
        }

        bool oldMemoryKey;                  // the memory was read from bot 1's key of old («claudebot»): dropped at the next save

        // ---- the bot entity ----

        bool IsOurs(Entity e) => e is EntityPlayerBot && e.Attributes.GetString("claudebot") != null && e.Attributes.GetInt("claudebotId", 1) == def.Id;

        void OnEntityAppears(Entity e)
        {
            if (!IsOurs(e)) return;
            if (bot != null && bot != e && bot.Alive)
            {
                // A second copy (should not happen): keep the one we know.
                Log("second bot entity " + e.EntityId + " found, removing it");
                e.Die(EnumDespawnReason.Removed);
                return;
            }
            bot = (EntityPlayerBot)e;
            botId = e.EntityId;
            PrepareBody();
            WatchHurt();                // hurt and by whom: events «hurt» (Wounds.cs)
            Emit(Ev("bot", "msg", "bot is in the world at " + P(bot.ServerPos.XYZ)));
        }

        void OnEntityGone(Entity e, EntityDespawnData reason)
        {
            if (e != bot) return;
            lastPos = bot.ServerPos.XYZ;
            string why = reason == null ? "?" : reason.Reason.ToString();
            bot = null;
            Emit(Ev("bot", "msg", "bot left the world: " + why));
            if (job != null) FinishJob("failed", "the bot left the world (" + why + ")");
        }

        // ---- orders ----

        // An order whose place was not loaded is asked again by the mod itself a moment later, while the land loads (18.10,
        // e145: «part of that area is not loaded; loading it now, ask again in a few seconds» — 50 failed finds in 3 hours
        // in Смоляной Бор, each one a failure for the routine, the elder's session and the overseer's loops).
        readonly List<KeyValuePair<double, JObject>> loadingOrders = new List<KeyValuePair<double, JObject>>();
        const int LoadingTries = 4;
        const double LoadingWait = 2.5;

        FolderWatch ordersIn;       // claudebots/N/in (FolderWatch.cs)

        void PollOrders(float dt)
        {
            // Not while the server stops: 19.10 16:12:43 (e359) Вышата's craft was taken in its «last tick», after the world
            // was saved — accepted, never begun, and no word of it after the restart; his routine waited for its end and
            // went round again and again. Left in the folder, the order gets its «dropped» at the next start.
            if (sapi.Server.CurrentRunPhase != EnumServerRunPhase.RunGame) return;
            if (loadingOrders.Count > 0)
            {
                double now = Seconds;
                List<KeyValuePair<double, JObject>> due = loadingOrders.FindAll(p => p.Key <= now);
                loadingOrders.RemoveAll(p => p.Key <= now);
                foreach (KeyValuePair<double, JObject> p in due) RunOrder(p.Value);
            }
            // The folder looked at when something came into it (FolderWatch.cs; 28.11 stage Г), oldest first; a file still
            // being written is left for the next poll.
            if (ordersIn == null) ordersIn = new FolderWatch(inDir);
            foreach (string[] f in ordersIn.Take())
            {
                JObject o;
                try { o = JObject.Parse(f[1]); }
                catch (Exception e) { Emit(Ev("error", "msg", "bad order " + Path.GetFileName(f[0]) + ": " + e.Message)); continue; }
                PauseStroll(45);            // its brain is busy with it: no stroll for a while
                RunOrder(o);
            }
        }

        void RunOrder(JObject o)
        {
            string id = (string)o["id"] ?? "?";
            string verb = (string)o["do"] ?? "";
            try
            {
                Order(id, verb, o);
            }
            catch (TaskFail fail)
            {
                int tries = (int?)o["loadingTries"] ?? 0;
                // once=true: asked only to have the land loaded ahead (a travel's hops), answered at once as before
                if (fail.Message.Contains("loading it now") && tries < LoadingTries && !((bool?)o["once"] ?? false))
                {
                    o["loadingTries"] = tries + 1;
                    loadingOrders.Add(new KeyValuePair<double, JObject>(Seconds + LoadingWait, o));
                    return;
                }
                JObject ev = TaskEv(id, verb, "failed", fail.Message + (tries > 0 ? " (asked " + (tries + 1) + " times while it loaded)" + FarNote(o) : ""));
                if (fail.Reason != null) ev["reason"] = fail.Reason;
                Emit(ev);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] order " + verb + " failed: " + e);
                Emit(TaskEv(id, verb, "failed", "error: " + e.Message));
            }
        }

        /// <summary>
        /// For an order still not loaded after its asks: how far the place is and what to do (20.10 e399: a find asked again
        /// and again of land that would not load). Empty when the order names no place.
        /// </summary>
        string FarNote(JObject o)
        {
            double x, z;
            try
            {
                if (bot == null || o["x"] == null || o["z"] == null) return "";
                x = (double)o["x"];
                z = (double)o["z"];
            }
            catch (Exception)
            {
                return "";
            }
            double d = HorizDist(bot.ServerPos.XYZ, new Vec3d(x, bot.ServerPos.Y, z));
            if (d < 48) return "; the land there is still loading — ask again in a minute";
            return "; that place is " + N(d) + " m from me and its land did not load: walk nearer (go " + (int)x + "," + (int)z
                + ") and ask there, or ask again in a minute — the same ask at once gets the same answer";
        }

        // ---- events for Claude ----

        static double Now() => DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;

        JObject Ev(string type, string key = null, object value = null)
        {
            var e = new JObject { ["type"] = type };
            if (key != null) e[key] = value == null ? null : JToken.FromObject(value);
            return e;
        }

        JObject TaskEv(string id, string verb, string state, string msg)
        {
            var e = new JObject { ["type"] = "task", ["id"] = id, ["do"] = verb, ["state"] = state };
            if (msg != null) e["msg"] = msg;
            if (state == "failed") e["reason"] = FailReason(msg);      // why, in a word: no_path, not_loaded, no_item... (Stuck.cs)
            return e;
        }

        void Emit(JObject e)
        {
            // Walks that failed are counted, a work done afoot ends being stuck (Stuck.cs): the bot's quiet jobs too.
            if ((string)e["type"] == "task") StuckNews(e);
            // The bot's own quiet jobs (back into its zone, Idle.cs) are nobody's orders: their progress is not news.
            if ((string)e["type"] == "task" && ((string)e["id"] ?? "").StartsWith("idle", StringComparison.Ordinal)) return;
            e["seq"] = ++eventSeq;
            e["t"] = Math.Round(Now(), 2);
            try
            {
                File.AppendAllText(eventsPath, e.ToString(Formatting.None) + "\n");
            }
            catch (Exception ex)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write event: " + ex.Message);
            }
        }

        void RotateEvents()
        {
            try
            {
                var fi = new FileInfo(eventsPath);
                if (fi.Exists && fi.Length > 4 * 1024 * 1024) File.Move(eventsPath, eventsPath + ".old", true);
            }
            catch { }
        }

        // ---- chat ----

        internal static string Unescape(string s) => s.Replace("&lt;", "<").Replace("&gt;", ">");
        static string Escape(string s) => s.Replace("<", "&lt;").Replace(">", "&gt;");

        /// <summary>A chat line (VTML) in the bot's colour (BotDef.Color, checked to be #rrggbb).</summary>
        string Colored(string vtml) => def != null && def.Color != null ? "<font color=\"" + def.Color + "\">" + vtml + "</font>" : vtml;

        /// <summary>A player's chat line; the manager has decided whether it is for this bot.</summary>
        internal void HearChat(IServerPlayer byPlayer, int channelId, string text, bool toBot, bool inTab = false, string why = null, long line = 0)
        {
            try
            {
                var e = Ev("chat");
                e["from"] = byPlayer.PlayerName;
                e["text"] = text;
                e["channel"] = channelId;
                if (line > 0) e["line"] = line;                 // the same number in every bot's copy of this line
                if (toBot && why != null) e["why"] = why;       // why it is this bot's: name, near(-talk), talk, nearest, at
                EntityPlayer pe = byPlayer.Entity;
                if (pe != null)
                {
                    e["pos"] = Arr(pe.ServerPos.XYZ);
                    if (bot != null) e["dist"] = Math.Round(pe.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1);
                    // The server traces every player's view each tick; fall back to our own ray.
                    BlockSelection sel = byPlayer.CurrentBlockSelection ?? LookedAt(pe, 12);
                    if (sel != null)
                    {
                        e["look"] = new JArray(sel.Position.X, sel.Position.Y, sel.Position.Z);
                        Block b = sapi.World.BlockAccessor.GetBlock(sel.Position);
                        e["lookBlock"] = b.Code == null ? "?" : b.Code.ToShortString();
                    }
                    ItemSlot held = pe.RightHandItemSlot;
                    if (held != null && !held.Empty) e["held"] = held.Itemstack.Collectible.Code.ToShortString();
                    // Whom or what the speaker looks at (a bot, an animal, a thing on the ground): "this one", "that cow".
                    try
                    {
                        Entity lookE = LookedAtEntity(pe, 32);
                        if (lookE != null) e["lookEntity"] = EntityRef(lookE);
                    }
                    catch (Exception ex)
                    {
                        SenseFail("lookEntity", ex);        // never at the cost of the chat line itself
                    }
                }
                e["toBot"] = toBot;
                if (inTab) e["tab"] = true;                 // written in the bot's own tab: answer with tell
                double standing = Rep(byPlayer.PlayerName);
                e["rep"] = Math.Round(standing);
                e["repLevel"] = RepLevel(standing);
                if (WaryRules.On)
                {
                    // (a wary village, Wary.cs: the village's standing of him too — the soul weighs his request by both)
                    double vs = VillageStanding(byPlayer.PlayerName);
                    e["wary"] = true;
                    e["villageRep"] = Math.Round(vs);
                    e["villageLevel"] = RepLevel(vs);
                }
                if (toBot)
                {
                    // A line that is only «maybe yours» does not make this bot the player's partner for the lines to come
                    // (18.11: all four bots that got «возьми кирку» took the last-talked slot; the next nameless line went to
                    // whichever had been told last): the mark stays until the bot speaks to them or gets a line meant for it.
                    long wasAt;
                    if (why != "maybe" || !TalksWith(byPlayer.PlayerName, out wasAt))
                    {
                        talkPartner = byPlayer.PlayerName;
                        talkPartnerMs = sapi.World.ElapsedMilliseconds;
                        talkMaybeMs = why == "maybe" ? talkPartnerMs : -1;
                    }
                    partnerPanel = false;
                    partnerPublic = !inTab;         // asked in the general chat: answered there (in the tab: in the tab)
                    PauseStroll(30);
                    // Short everyday orders are done at once, without waiting for Claude; Claude is told. A bot that
                    // cannot stand the player (Deals.cs) does nothing for them and says so once a minute.
                    string quick = null;
                    if (inTab) answerTab = byPlayer;
                    try
                    {
                        // A resident with a soul (soul.json on): no word is done by the mod itself — «стоп», «жди», «за мной»,
                        // «иди сюда» (QuickReaction), «да»/«нет» to a deal in the tab (DealWord), nor «we have nothing to talk
                        // about» for one it cannot stand: the chat event goes to the soul, which decides (go, refuse, ask
                        // why); the standing is in rep/repLevel.
                        if (SoulOn) { }
                        else if (standing <= -60)
                        {
                            e["cold"] = true;
                            if (Seconds - lastCold > 60)
                            {
                                lastCold = Seconds;
                                Say("Не о чем нам говорить.");
                            }
                            quick = "cold";
                        }
                        else
                        {
                            if (inTab) quick = DealWord(byPlayer, text);
                            // "Пошли", "стоп" without a name are done at once only near the player: from afar the line
                            // may be meant for another bot (the brain hears it and decides).
                            if (quick == null && why != "maybe" && (inTab || Named(text) || (pe != null && bot != null && pe.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= QuickReach)))
                                quick = QuickReaction(byPlayer, text);
                        }
                    }
                    finally
                    {
                        answerTab = null;
                    }
                    if (quick != null) e["handled"] = quick;
                    else if (bot != null && pe != null)
                    {
                        // Heard you: turns to you and nods while Claude thinks of an answer.
                        Attend(pe, 20);
                        Emote("nod", 1.2);
                    }
                }
                Emit(e);
            }
            catch (Exception ex)
            {
                sapi.Logger.Warning("[ClaudeBot] chat handler: " + ex);
            }
        }

        /// <summary>
        /// Another bot's line reaches this one: told to it alone (priv: nobody else got it, wherever the two are; Talk.cs
        /// TellBot), or said aloud within earshot (toMe: it names this bot or speaks to all near, «Всем», «Ребята»…; else it
        /// is only overheard: a note, nothing to answer). why: name, group, private. line: the same number as in the
        /// speaker's own note of it (the panel's chat joins them).
        /// </summary>
        internal void HearBot(ClaudeBotSystem from, string text, bool toMe, bool priv = false, long line = 0, string why = null)
        {
            toMe = toMe || priv;
            var e = Ev("chat");
            e["from"] = from.botName;
            e["fromBot"] = from.def.Id;
            e["text"] = text;
            if (line > 0) e["line"] = line;
            double dist = DistanceToBot(from);
            if (from.bot != null)
            {
                e["pos"] = Arr(from.bot.ServerPos.XYZ);
                if (dist < double.MaxValue) e["dist"] = Math.Round(dist, 1);
            }
            e["toBot"] = toMe;
            if (priv)
            {
                e["private"] = true;
                e["tab"] = true;                    // like a player's line in the tab: for this bot alone, answered with tell
            }
            else e["aloud"] = true;                 // said aloud near this bot
            if (toMe && why != null) e["why"] = why;
            Emit(e);
            if (!toMe) return;
            partnerBot = from;                      // its nameless lines now go back to that bot (Say)
            partnerBotMs = sapi.World.ElapsedMilliseconds;
            PauseStroll(20);
            if (dist <= VoiceRange) Attend(from.bot, 15);       // spoken to from near by: turns to the one speaking
        }

        /// <summary>How far another bot's body is from this one's (MaxValue when either is out of the world).</summary>
        internal double DistanceToBot(ClaudeBotSystem other) =>
            bot == null || other == null || other.bot == null ? double.MaxValue : other.bot.ServerPos.DistanceTo(bot.ServerPos.XYZ);

        // ---- attention: whom the bot looks at when it is not busy ----
        // The one it deals with: who spoke to it, whom it speaks to (named in its line), a bot that called it.
        // That lasts a while (or as long as they keep talking); then it stands as it stood.
        Entity attention;
        double attentionUntil;

        void Attend(Entity who, double sec)
        {
            if (who == null || bot == null || who == bot || !who.Alive) return;
            attention = who;
            attentionUntil = Seconds + sec;
            if (job == null && eatUntil <= 0) FaceTowards(who.ServerPos.XYZ);
        }

        /// <summary>While idle: keeps facing the one it attends to, while that lasts and they stay near.</summary>
        void KeepAttention()
        {
            if (attention == null) return;
            if (Seconds > attentionUntil || !attention.Alive || attention.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 24)
            {
                attention = null;
                return;
            }
            FaceTowards(attention.ServerPos.XYZ);
        }

        /// <summary>
        /// A player online or another bot in the world, by name; a bot's name in any case too ("Клоду"). Null if none:
        /// orders that take player= (give, come, follow, look, goto...) work for both.
        /// </summary>
        internal Entity Someone(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return null;
            string n = name.Trim().TrimStart('@');
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p.Entity != null && InGame(p) && p.PlayerName.Equals(n, StringComparison.OrdinalIgnoreCase)) return p.Entity;
            }
            string w = BotManager.Low(n);
            foreach (ClaudeBotSystem b in mgr.Bots)
            {
                if (b != this && b.InWorld && b.AnswersTo(w)) return b.bot;
            }
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p.Entity != null && InGame(p) && BotManager.IsNameForm(w, p.PlayerName)) return p.Entity;
            }
            return null;
        }

        /// <summary>The player is really in the game: not still connecting or loading the world (AllOnlinePlayers has those
        /// too; a line told then is lost — 12.11, the elder). Such a player counts as away: a tell becomes a letter.</summary>
        internal static bool InGame(IPlayer p) => p is IServerPlayer sp && sp.ConnectionState == EnumClientState.Playing;

        /// <summary>The bot (of the list) that has this body, or null for a player or anything else.</summary>
        internal ClaudeBotSystem BotOf(Entity e)
        {
            if (e == null) return null;
            foreach (ClaudeBotSystem b in mgr.Bots) if (b.bot == e) return b;
            return null;
        }

        string NameOf(Entity e)
        {
            ClaudeBotSystem b = BotOf(e);
            if (b != null) return b.botName;
            var pe = e as EntityPlayer;
            return pe != null && pe.Player != null ? pe.Player.PlayerName : e.GetName();
        }

        /// <summary>The first player or bot a line names ("Клод, несу тебе траву" -> Клод), or null.</summary>
        Entity NamedIn(string text)
        {
            foreach (string w in BotManager.Words(text))
            {
                foreach (IPlayer p in sapi.World.AllOnlinePlayers)
                {
                    if (p.Entity != null && BotManager.IsNameForm(w, p.PlayerName)) return p.Entity;
                }
                foreach (ClaudeBotSystem b in mgr.Bots)
                {
                    if (b != this && b.InWorld && b.AnswersTo(w)) return b.bot;
                }
            }
            return null;
        }

        // Orders the bot understands by itself (the whole message, without its name and punctuation).
        static readonly string[][] QuickOrders =
        {
            new[] { "stop", "стоп", "стой", "хватит", "отмена", "остановись", "замри", "stop" },
            new[] { "follow", "иди за мной", "за мной", "следуй за мной", "пошли со мной", "пойдём со мной", "пошли", "пойдём", "follow me" },
            new[] { "come", "иди сюда", "ко мне", "подойди", "подойди ко мне", "иди ко мне", "сюда", "come here" },
            new[] { "wait", "жди здесь", "жди", "подожди", "подожди здесь", "стой здесь", "оставайся здесь", "wait here" },
        };

        string Normalize(string text)
        {
            string t = " " + text.ToLowerInvariant().Replace('ё', 'е') + " ";
            foreach (char c in ",.!?…:;-—\"'()") t = t.Replace(c, ' ');
            t = t.Replace("@", " ");
            var words = new List<string>();
            foreach (string w in t.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries))
            {
                if (words.Count == 0 && BotManager.IsFirstGroupWord(w)) continue;   // «все за мной» is «за мной» to each (11.11)
                if (!mgr.IsAnyName(w) && !BotManager.IsGroupWord(w)) words.Add(w);
            }
            return string.Join(" ", words);
        }

        string QuickReaction(IServerPlayer p, string text)
        {
            if (bot == null || !bot.Alive) return null;
            string t = Normalize(text);
            foreach (string[] q in QuickOrders)
            {
                for (int i = 1; i < q.Length; i++)
                {
                    if (t != q[i]) continue;
                    // Never for a resident with a soul: its chat words are the soul's to weigh (HearChat, HearPanelLine).
                    switch (q[0])
                    {
                        case "stop":
                            StopAll("stopped by " + p.PlayerName);
                            PauseStroll(120);
                            Attend(p.Entity, 15);
                            Say("Стою.");
                            break;
                        case "wait":
                            StopAll("told to wait by " + p.PlayerName);
                            StopStroll();
                            holding = true;         // stays put (no strolls) until its next work
                            Attend(p.Entity, 20);
                            Say("Жду здесь.");
                            break;
                        case "follow":
                            if (Rep(p.PlayerName) <= -20) { Say("Не пойду я с тобой."); return "refused"; }
                            StartJob("follow", FollowSkill(p.PlayerName, 3));
                            Say("Иду за тобой.");
                            break;
                        case "come":
                            if (Rep(p.PlayerName) <= -20) { Say("Сам подходи, если надо."); return "refused"; }
                            StartJob("come", ComeSkill(p.PlayerName));
                            Say("Иду!");
                            break;
                    }
                    return q[0];
                }
            }
            return null;
        }

        int chatJobs;
        double lastCold = -100;

        // How far a player may be for a short order without the bot's name ("пошли", "стоп") to be done by the mod itself.
        const double QuickReach = 64;

        /// <summary>Whether a line names this bot.</summary>
        bool Named(string text)
        {
            foreach (string w in BotManager.Words(text)) if (AnswersTo(w)) return true;
            return false;
        }

        static readonly string[] YesWords = { "да", "давай", "согласен", "согласна", "беру", "оплачиваю", "плачу", "по рукам", "идёт", "идет", "ок", "договорились" };
        static readonly string[] NoWords = { "нет", "не надо", "отказываюсь", "не буду", "передумал", "передумала", "не нужно" };

        /// <summary>"да"/"нет" in the tab while a deal waits for the player: pays for it or turns it down (Deals.cs).</summary>
        string DealWord(IServerPlayer p, string text)
        {
            Deal d = OpenDealOf(p.PlayerName);
            if (d == null || d.State != "offered") return null;
            string t = Normalize(text);
            if (Array.IndexOf(YesWords, t) >= 0)
            {
                PayDeal(p, d.Id);
                return "pay";
            }
            if (Array.IndexOf(NoWords, t) >= 0)
            {
                CancelDealBy(p, d.Id);
                return "decline";
            }
            return null;
        }

        /// <summary>A job the bot starts by itself (from chat), replacing what it was doing.</summary>
        void StartJob(string verb, IEnumerable<object> steps)
        {
            StopAll("replaced by an order from chat");
            var j = new BotJob { Id = "chat" + (++chatJobs), Verb = verb, Args = new JObject(), Steps = steps.GetEnumerator() };
            queue.Add(j);
            Emit(TaskEv(j.Id, verb, "accepted", "from chat"));
        }

        /// <summary>A gesture of the player body (nod, wave, shrug, laugh, cheer, bow, facepalm, lookaround, cry, rage).</summary>
        void Emote(string anim, double seconds)
        {
            if (bot == null) return;
            PlayAnim(anim);
            sapi.Event.RegisterCallback(dt => StopAnim(anim), (int)(seconds * 1000));
        }

        // The game's voice sounds; the skin part "voicetype" names them (clarinete is clarinet.ogg).
        AssetLocation Voice
        {
            get
            {
                string v = def != null && def.Look != null ? (string)def.Look["voicetype"] : null;
                if (v == null || v == "clarinete") v = "clarinet";
                return new AssetLocation("game:sounds/voice/" + v);
            }
        }

        float VoicePitch
        {
            get
            {
                string p = def != null && def.Look != null ? (string)def.Look["voicepitch"] : null;
                switch (p)
                {
                    case "verylow": return 0.7f;
                    case "low": return 0.85f;
                    case "high": return 1.15f;
                    case "veryhigh": return 1.3f;
                    default: return 1f;
                }
            }
        }

        // ---- speaking: privately to whom a line is for, or aloud for those near ----

        // How far a bot's voice carries: a line said aloud reaches the players and the bots this near, nobody else.
        internal const double VoiceRange = 16;
        internal const double TalkRange = 50;   // a line for a player in the general chat: heard this far (11.11, as players' chat)

        // How long the one the bot talks with (who spoke to it, or whom it told something) gets its lines that name nobody.
        const long ReplyMs = 150000;

        /// <summary>
        /// The bot speaks. Bots do not write in the general chat (10.10, the admin's wish: no chatter for everyone to read and
        /// every bot to answer): a line goes privately to whom it is for, or is said aloud for those near.
        ///  - to: to these players or bots (names by commas), wherever they are; to=all: aloud; to=place: in the chat of
        ///    its village or the base (PlaceChat.cs);
        ///  - an answer to a line from its tab given at once (quick orders): back in the tab;
        ///  - «Всем …», «Ребята, …», «Привет всем» (one of its first two words): aloud, for all near;
        ///  - a line that calls someone by name ("Тихон, принеси дров", "Готово, PlayerA!"): to them;
        ///  - else to the one it talks with now (Partner: a player or a bot that spoke to it lately);
        ///  - else aloud: the players within VoiceRange see it in their general chat, the bots there hear it.
        /// Privately (Talk.cs): a player gets it in the bot's tab (out of the game: a letter), a bot hears it as said to it,
        /// nobody else gets anything; the admin panel shows it from the events. Returns what became of the line.
        /// </summary>
        public string Say(string text, string to = null)
        {
            if (string.IsNullOrWhiteSpace(text)) return "nothing to say";
            text = text.Trim();
            if (!string.IsNullOrWhiteSpace(to))
            {
                string t = BotManager.Low(to.Trim());
                if (IsPlaceWord(t)) return SayInPlace(text, t);
                if (t == "all" || t == "*" || t == "near" || t == "всем" || t == "все" || t == "рядом") return SayAloud(text);
                var told = new List<string>();
                foreach (string n in to.Split(','))
                {
                    if (n.Trim().Length == 0) continue;
                    if (AnswerPublicly(n))
                    {
                        told.Add(SayPublic(text, talkPartner) + " in the general chat");
                        continue;
                    }
                    string r = PrivateTo(n.Trim(), text, false);
                    if (r == null) throw new TaskFail(WhyNot(n.Trim()) + (told.Count > 0 ? " (told " + string.Join(", ", told) + ")" : ""));
                    told.Add(r);
                }
                if (told.Count > 0) return "told " + string.Join(", ", told) + (told.Count == 1 && told[0].EndsWith(" in the general chat") ? "" : " privately");
            }
            if (answerTab != null)
            {
                TellTo(answerTab, text);
                return "told " + answerTab.PlayerName + " privately";
            }
            if (ToAll(text)) return SayAloud(text);
            var called = new List<string>();
            foreach (string n in Called(text))
            {
                if (AnswerPublicly(n))
                {
                    if (!called.Exists(c => c.EndsWith(" in the general chat"))) called.Add(SayPublic(text, talkPartner) + " in the general chat");
                    continue;
                }
                string r = PrivateTo(n, text, false);
                if (r != null) called.Add(r);
            }
            if (called.Count > 0) return "told " + string.Join(", ", called) + " (called by name)";
            string partner = Partner();
            if (partner != null && AnswerPublicly(partner)) return "answered " + SayPublic(text, partner) + " in the general chat (they asked there)";
            if (partner != null)
            {
                string r = PrivateTo(partner, text, false);
                if (r != null) return "told " + r + " privately (we are talking)";
            }
            return SayAloud(text);
        }

        /// <summary>Whether an answer to this one goes in the general chat: the one it talks with spoke to it there lately.</summary>
        bool AnswerPublicly(string name)
        {
            if (!partnerPublic || talkPartner == null || name == null) return false;
            if (sapi.World.ElapsedMilliseconds - talkPartnerMs >= ReplyMs) return false;
            return string.Equals(talkPartner, name.Trim().TrimStart('@'), StringComparison.OrdinalIgnoreCase);
        }

        /// <summary>
        /// An answer in the general chat to a player who spoke to the bot there (the admin's wish, 10.10: answered where
        /// asked; a line in the bot's tab is answered in the tab): every player sees it, as a player's line; the bots do
        /// not take it up (with each other they talk privately). Returns the player's name.
        /// </summary>
        string SayPublic(string text, string toName)
        {
            string esc = Escape(text);
            string data = "from: " + (bot != null ? bot.EntityId : 0) + ",withoutPrefix:" + esc;
            string vtml = Colored("<strong>" + Escape(botName) + ":</strong> " + esc);
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)      // within TalkRange, and the one asked wherever they are (11.11)
            {
                var sp = pl as IServerPlayer;
                if (sp == null || sp.ConnectionState != EnumClientState.Playing) continue;
                bool his = string.Equals(sp.PlayerName, toName, StringComparison.OrdinalIgnoreCase);
                if (!his && (bot == null || sp.Entity == null || sp.Entity.ServerPos.Dimension != bot.ServerPos.Dimension
                             || sp.Entity.ServerPos.XYZ.DistanceTo(bot.ServerPos.XYZ) > TalkRange)) continue;
                sp.SendMessage(GlobalConstants.GeneralChatGroup, vtml, EnumChatType.OthersMessage, data);
            }
            sapi.Logger.Chat("0 | " + botName + ": " + text.Replace("{", "{{").Replace("}", "}}"));
            long line = mgr != null ? mgr.NextLine() : 0;
            var e = Ev("say", "text", text);
            e["re"] = toName;
            e["reHow"] = "reply";
            e["public"] = true;
            if (line > 0) e["line"] = line;
            Emit(e);
            talkPartnerMs = sapi.World.ElapsedMilliseconds;     // the talk goes on
            if (bot != null)
            {
                IPlayer p = PlayerByName(toName);
                if (p != null && p.Entity != null && p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= VoiceRange) Attend(p.Entity, 15);
                Hum(text);
            }
            return toName;
        }

        /// <summary>
        /// A line said aloud: the players within VoiceRange see it in their general chat (in the bot's colour, with the data a
        /// player's line has), the bots there hear it (BotManager.BotSaidAloud: for those it names, or for all with «Всем»,
        /// «Ребята»…); nobody further off gets anything. A few notes of its voice and the talk animation go with it.
        /// </summary>
        string SayAloud(string text)
        {
            string esc = Escape(text);
            string data = "from: " + (bot != null ? bot.EntityId : 0) + ",withoutPrefix:" + esc;
            string vtml = Colored("<strong>" + Escape(botName) + ":</strong> " + esc);
            var heard = new List<string>();
            if (bot != null)
            {
                foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
                {
                    var p = pl as IServerPlayer;
                    if (p == null || p.Entity == null || p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) > VoiceRange) continue;
                    p.SendMessage(GlobalConstants.GeneralChatGroup, vtml, EnumChatType.OthersMessage, data);
                    heard.Add(p.PlayerName);
                }
            }
            sapi.Logger.Chat("0 | " + botName + ": " + text.Replace("{", "{{").Replace("}", "}}"));
            long line = mgr != null ? mgr.NextLine() : 0;
            if (mgr != null && bot != null) heard.AddRange(mgr.BotSaidAloud(this, text, line));
            var e = Ev("say", "text", text);
            e["aloud"] = true;
            var who = new JArray();
            foreach (string n in heard) who.Add(n);
            e["heard"] = who;
            if (line > 0) e["line"] = line;
            Entity named = NamedIn(text);
            if (named != null)
            {
                var tp = named as EntityPlayer;
                e["re"] = tp != null && tp.Player != null ? tp.Player.PlayerName : NameOfBot(named);   // for the panel's chat
                e["reHow"] = "named";
            }
            Emit(e);
            if (bot == null) return "said aloud, but I am not in the world: nobody heard it";
            // Speaking of someone near: turns to them (and what it throws next goes their way).
            if (named != null && named.ServerPos.DistanceTo(bot.ServerPos.XYZ) <= VoiceRange) Attend(named, 15);
            // Players' voices are client-side only; the bot hums a few notes of its own (like the game's talk util).
            Hum(text);
            return heard.Count == 0 ? "said aloud, nobody within " + VoiceRange + " m heard it (to reach someone: tell player=Name)"
                : "said aloud, heard by " + string.Join(", ", heard);
        }

        /// <summary>Whether a line speaks to all near: «Всем привет», «Ребята, ужин», «Привет всем», «Эй, народ» (its first two words).</summary>
        internal static bool ToAll(string text)
        {
            string[] w = BotManager.Words(text);
            return (w.Length > 0 && (BotManager.IsGroupWord(w[0]) || BotManager.IsFirstGroupWord(w[0])))
                || (w.Length > 1 && BotManager.IsGroupWord(w[1]));
        }

        // What sets a name apart as a call: "Тихон, …", "…, PlayerA!", "— Аве?", "(Ждана)".
        const string CallMarks = ",.!?;:…—–-()«»\"'";

        /// <summary>
        /// Whom a line calls by name: a name as it is (Тихон, not Тихону), at the start or the end of the line or set apart by
        /// punctuation ("Тихон, принеси дров", "Готово, PlayerA!", "Слушай, Аве, …"), or with "@" ("@Аве …"). Bots in the
        /// world and players online or known to the server; not the bot itself. Their names as the game has them.
        /// </summary>
        List<string> Called(string text)
        {
            var res = new List<string>();
            int n = text.Length, i = 0;
            while (i < n)
            {
                if (!IsNameChar(text[i]) && text[i] != '@')
                {
                    i++;
                    continue;
                }
                int start = i;
                bool at = text[i] == '@';
                while (i < n && text[i] == '@') i++;
                int ws = i;
                while (i < n && IsNameChar(text[i])) i++;
                if (i == ws) continue;
                char before = MarkNear(text, start - 1, -1), after = MarkNear(text, i, 1);
                bool apart = at || ((before == '\0' || CallMarks.IndexOf(before) >= 0) && (after == '\0' || CallMarks.IndexOf(after) >= 0));
                if (!apart) continue;
                string who = CalledName(text.Substring(ws, i - ws));
                if (who != null && !res.Contains(who)) res.Add(who);
            }
            return res;
        }

        static bool IsNameChar(char c) => char.IsLetterOrDigit(c) || c == '_';

        /// <summary>The first character that is not a space from k on (dir 1) or back (dir -1); '\0' past an end of the line.</summary>
        static char MarkNear(string text, int k, int dir)
        {
            while (k >= 0 && k < text.Length && char.IsWhiteSpace(text[k])) k += dir;
            return k >= 0 && k < text.Length ? text[k] : '\0';
        }

        /// <summary>The bot (in the world, not this one) or the player (online, or known to the server) a word names as it is; null if none.</summary>
        string CalledName(string word)
        {
            string w = BotManager.Low(word);
            if (mgr != null)
            {
                foreach (ClaudeBotSystem b in mgr.Bots)
                {
                    if (b != this && b.InWorld && !b.def.Removing && b.IsCalled(w)) return b.botName;
                }
            }
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p.PlayerName.Equals(word, StringComparison.OrdinalIgnoreCase)) return p.PlayerName;
            }
            if (word.Length < 3) return null;
            try
            {
                IServerPlayerData pd = sapi.PlayerData.GetPlayerDataByLastKnownName(word);
                return pd != null ? pd.LastKnownPlayername : null;
            }
            catch
            {
                return null;
            }
        }

        /// <summary>
        /// The one the bot talks with now, within ReplyMs: the player who spoke to it or whom it told something, or the bot
        /// that spoke to it, whichever was later (a talk in its tab counts while it is fresh); null when it talks with nobody.
        /// </summary>
        string Partner()
        {
            long now = sapi.World.ElapsedMilliseconds;
            bool withPlayer = talkPartner != null && now - talkPartnerMs < ReplyMs;
            bool withBot = partnerBot != null && partnerBot != this && partnerBot.InWorld && now - partnerBotMs < ReplyMs
                && mgr != null && Array.IndexOf(mgr.Bots, partnerBot) >= 0;
            if (withBot && (!withPlayer || partnerBotMs > talkPartnerMs)) return partnerBot.botName;
            if (withPlayer) return talkPartner;
            IServerPlayer inTab = TabPartner();
            return inTab != null ? inTab.PlayerName : null;
        }

        // ---- helpers ----

        static string N(double v) => v.ToString("0.##", CultureInfo.InvariantCulture);
        static string P(Vec3d v) => N(v.X) + " " + N(v.Y) + " " + N(v.Z);
        static string P(BlockPos v) => v.X + " " + v.Y + " " + v.Z;
        static JArray Arr(Vec3d v) => new JArray(Math.Round(v.X, 2), Math.Round(v.Y, 2), Math.Round(v.Z, 2));
        static JArray Arr(BlockPos v) => new JArray(v.X, v.Y, v.Z);

        static string CodeOf(ItemStack st) => st == null || st.Collectible == null ? null : st.Collectible.Code.ToShortString();
        static string CodeOf(ItemSlot s) => s == null || s.Empty ? null : CodeOf(s.Itemstack);

        BlockSelection LookedAt(EntityAgent who, double range)
        {
            Vec3d eye = who.ServerPos.XYZ.Add(who.LocalEyePos.X, who.LocalEyePos.Y, who.LocalEyePos.Z);
            Vec3f view = who.ServerPos.GetViewVector();
            Vec3d to = eye.AddCopy(view.X * range, view.Y * range, view.Z * range);
            BlockSelection bs = null;
            EntitySelection es = null;
            sapi.World.RayTraceForSelection(eye, to, ref bs, ref es);
            return bs;
        }

        /// <summary>
        /// The creature or thing on the ground one looks at, along the view within range: the first one the line meets
        /// before a block one cannot see through (grass and flowers are looked past); null: none.
        /// </summary>
        Entity LookedAtEntity(EntityAgent who, double range)
        {
            Vec3d eye = who.ServerPos.XYZ.Add(who.LocalEyePos.X, who.LocalEyePos.Y, who.LocalEyePos.Z);
            Vec3f view = who.ServerPos.GetViewVector();
            Vec3d to = eye.AddCopy(view.X * range, view.Y * range, view.Z * range);
            BlockSelection bs = null;
            EntitySelection es = null;
            BlockFilter solid = (p, b) => b != null && b.CollisionBoxes != null && b.CollisionBoxes.Length > 0;
            EntityFilter others = en => en != null && en.EntityId != who.EntityId && en.Alive;
            try
            {
                sapi.World.RayTraceForSelection(eye, to, ref bs, ref es, solid, others);
            }
            catch (Exception)
            {
                return null;
            }
            return es == null ? null : es.Entity;
        }

        /// <summary>{name, code, id, pos} of a creature, a player, a bot or a thing on the ground (for the soul's events).</summary>
        JObject EntityRef(Entity e)
        {
            string name, code;
            var item = e as EntityItem;
            if (item != null && item.Itemstack != null)
            {
                name = item.Itemstack.GetName();
                code = CodeOf(item.Itemstack);
            }
            else
            {
                name = NameOf(e);
                code = e.Code == null ? "?" : e.Code.ToShortString();
            }
            ClaudeBotSystem b = BotOf(e);
            var j = new JObject { ["name"] = name, ["code"] = code, ["id"] = e.EntityId, ["pos"] = Arr(e.ServerPos.XYZ) };
            if (b != null) j["bot"] = b.def.Id;
            else if (e is EntityPlayer) j["player"] = true;
            return j;
        }
    }
}
