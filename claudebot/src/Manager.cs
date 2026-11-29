using System;
using System.Collections.Generic;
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
    /// <summary>What the world keeps about one bot (in the savegame, with the manager's list).</summary>
    public class BotDef
    {
        public int Id;
        public string Name;
        public bool Female;
        public JObject Look;            // skin part -> variant; null: the first bot's look
        public string Brain = "agent";  // who decides for it: "session" (an open Claude Code session), "agent" (its own small agent), "none"
        public string Model;            // the agent's model ("haiku", "sonnet"...); null: the brain runner's default
        public string Persona;          // its character, in the admin's words, for the agent
        public bool Removing;           // removed while its body was not loaded: goes as soon as the body appears
        public double Created;
        public bool Wander = true;      // strolls about its zone when it has nothing to do (Idle.cs)
        public JArray Zone;             // [x1, z1, x2, z2]: the yard it strolls in; null: around where its work ended
        public string Color;            // "#rrggbb": its lines in the chat, so players see which bot answered
        public int Group;               // the player group of its chat tab (Talk.cs); 0: not made yet
        public string[] Aliases;        // other names it answers to in the chat (lower case), as players spell it
        public double Hunger = 1;       // how fast it gets hungry, a player's pace times this (a village of bots far from food: less)
        public bool NightFree;          // up at night as it likes: the hurried night neither waits for it nor counts it asleep (NightSkip.cs)
        public bool Dead;               // died for good while the manager's permadeath was on (Permadeath.cs): no body comes back

        public JObject ToJson()
        {
            var o = new JObject { ["id"] = Id, ["name"] = Name, ["female"] = Female, ["brain"] = Brain, ["wander"] = Wander, ["nightFree"] = NightFree };
            if (Hunger != 1) o["hunger"] = Hunger;
            if (Zone != null) o["zone"] = Zone;
            if (Color != null) o["color"] = Color;
            if (Group > 0) o["group"] = Group;
            if (Aliases != null && Aliases.Length > 0) o["aliases"] = new JArray(Aliases);
            if (Look != null) o["look"] = Look;
            if (Model != null) o["model"] = Model;
            if (Persona != null) o["persona"] = Persona;
            if (Removing) o["removing"] = true;
            if (Dead) o["dead"] = true;
            if (Created > 0) o["created"] = Created;
            return o;
        }

        public static BotDef FromJson(JObject o)
        {
            return new BotDef
            {
                Id = (int?)o["id"] ?? 0,
                Name = (string)o["name"],
                Female = (bool?)o["female"] ?? false,
                Look = o["look"] as JObject,
                Brain = (string)o["brain"] ?? "agent",
                Model = (string)o["model"],
                Persona = (string)o["persona"],
                Removing = (bool?)o["removing"] ?? false,
                Dead = o["dead"] != null && o["dead"].Type == JTokenType.Boolean && (bool)o["dead"],
                Created = (double?)o["created"] ?? 0,
                Wander = (bool?)o["wander"] ?? true,
                Zone = o["zone"] as JArray,
                Color = (string)o["color"],
                Group = (int?)o["group"] ?? 0,
                Aliases = AliasesArg(o["aliases"]),
                Hunger = HungerArg(o["hunger"]) ?? 1,
                NightFree = o["nightFree"] != null && o["nightFree"].Type == JTokenType.Boolean && (bool)o["nightFree"],
            };
        }

        /// <summary>A yes or no from an order: true/false (also "true", 1, "да"...); none: null.</summary>
        public static bool? BoolArg(JToken t, string name)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            if (t.Type == JTokenType.Boolean) return (bool)t;
            string s = ((string)t ?? "").Trim().ToLowerInvariant();
            if (s == "true" || s == "1" || s == "yes" || s == "on" || s == "да") return true;
            if (s == "false" || s == "0" || s == "no" || s == "off" || s == "нет" || s == "") return false;
            throw new TaskFail(name + "=true|false");
        }

        /// <summary>hunger= from an order or the list: 0.1 to 2 (a player's pace is 1); none: unchanged.</summary>
        public static double? HungerArg(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            double v;
            if (!double.TryParse(((string)t ?? "").Replace(',', '.'), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out v)
                || v < 0.1 || v > 2) throw new TaskFail("hunger=0.1..2 (1: as a player)");
            return Math.Round(v, 2);
        }

        /// <summary>The manager's hungerScale: 0.05 to 2 (1: as a player); none: unchanged.</summary>
        public static double? HungerScaleArg(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            double v;
            if (!double.TryParse(((string)t ?? "").Replace(',', '.'), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out v)
                || v < 0.05 || v > 2) throw new TaskFail("hungerScale=0.05..2 (1: as a player)");
            return Math.Round(v, 2);
        }

        /// <summary>aliases= from an order or the list: ["Клауд","Claude"] or "Клауд,Claude"; empty: none.</summary>
        public static string[] AliasesArg(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            var all = new List<string>();
            var arr = t as JArray;          // by index: the mod compiler cannot take JArray as an IEnumerable
            int n = arr != null ? arr.Count : 1;
            for (int i = 0; i < n; i++)
            {
                foreach (string s in ((string)(arr != null ? arr[i] : t) ?? "").Split(','))
                {
                    string a = s.Trim().TrimStart('@').ToLowerInvariant();
                    if (a.Length >= 2 && !all.Contains(a)) all.Add(a);
                }
            }
            return all.Count == 0 ? null : all.ToArray();
        }

        /// <summary>color= from an order: #rrggbb (the # may be left out); none/empty: the bot gets a free colour of the palette.</summary>
        public static string ColorArg(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            string s = ((string)t ?? "").Trim().TrimStart('#').ToLowerInvariant();
            if (s == "" || s == "none" || s == "null") return null;
            if (s.Length != 6) throw new TaskFail("color=#rrggbb");
            foreach (char c in s) if ("0123456789abcdef".IndexOf(c) < 0) throw new TaskFail("color=#rrggbb");
            return "#" + s;
        }

        /// <summary>zone= from an order: four numbers x1,z1,x2,z2 (up to 256 blocks a side); none/null/empty clears it.</summary>
        public static JArray ZoneArg(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            if (t.Type == JTokenType.String && ((string)t == "" || (string)t == "none" || (string)t == "null")) return null;
            var a = t as JArray;
            if (a == null || a.Count != 4) throw new TaskFail("zone=x1,z1,x2,z2 (or zone=none)");
            int x1 = (int)Math.Floor((double)a[0]), z1 = (int)Math.Floor((double)a[1]), x2 = (int)Math.Floor((double)a[2]), z2 = (int)Math.Floor((double)a[3]);
            if (Math.Abs(x2 - x1) > 256 || Math.Abs(z2 - z1) > 256) throw new TaskFail("a zone of at most 256 blocks a side");
            return new JArray(Math.Min(x1, x2), Math.Min(z1, z2), Math.Max(x1, x2), Math.Max(z1, z2));
        }
    }

    /// <summary>
    /// Keeps any number of bots. Each bot is a ClaudeBotSystem with its own body, bag, jobs and files; the manager
    /// owns the game events and ticks and hands them to the bots, decides whom a chat line is for, and takes orders
    /// for the bots themselves through claudebots/in/*.json: create, remove, set, list (answers in claudebots/events.jsonl).
    /// claudebots/bots.json lists the bots and their files for the tools and the admin panel.
    /// Every bot's files are in claudebots/N/, the first's too (28.11: MoveFirstBotFiles moves its files of old once).
    /// </summary>
    public partial class BotManager : ModSystem
    {
        ICoreServerAPI sapi;
        readonly List<ClaudeBotSystem> bots = new List<ClaudeBotSystem>();
        readonly List<Entity> waiting = new List<Entity>();     // our bodies that appeared before the list was read
        int nextId = 1;                 // a new world: its first bot is №1 (an old list keeps its own «next»)
        // How fast every bot gets hungry, on top of its own hunger= (25.10: «настройка траты еды именно для
        // НПС» — the world's hunger speed is the players' too); kept in the list, set from the admin panel.
        internal double HungerScale = 1;
        // A resident's death is final (21.11, docs/permadeath-survival-audit.md P0-1): no body comes back, a record in
        // claudebots/N/dead.json, no word in the general chat (Permadeath.cs). Off: as ever, back in 10 s. Kept in the list,
        // set from the admin panel («Пермасмерть»).
        internal bool Permadeath;
        bool listLoaded;
        string dir, inDir, eventsPath, listPath;
        long eventSeq;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            dir = Path.Combine(GamePaths.DataPath, "claudebots");
            inDir = Path.Combine(dir, "in");
            eventsPath = Path.Combine(dir, "events.jsonl");
            listPath = Path.Combine(dir, "bots.json");
            MoveFirstBotFiles(GamePaths.DataPath, api.Logger);
            Directory.CreateDirectory(inDir);
            foreach (string f in Directory.GetFiles(inDir)) { try { File.Delete(f); } catch { } }     // stale

            api.Event.SaveGameLoaded += LoadList;
            api.Event.GameWorldSave += SaveAll;
            api.Event.PlayerChat += OnChat;
            api.Event.PlayerDeath += OnPlayerDeath;
            api.Event.OnEntityLoaded += OnEntityAppears;
            api.Event.OnEntitySpawn += OnEntityAppears;
            // What a resident with a soul notices (Notices.cs): a thing dropped near, a block a player broke or placed near.
            api.Event.OnEntitySpawn += e => { if (e is EntityItem item) foreach (ClaudeBotSystem b in All()) b.ThingAppeared(item); };
            // A player's block: into the world log when in a place (a broken store with what it held), and to the residents —
            // near ones as ever, all of that village's too (StoreJournal.cs PlayerBlock, Notices.cs).
            api.Event.DidBreakBlock += (p, oldId, sel) => { if (sel != null && p != null) PlayerBlock(p.PlayerName, p.PlayerUID, "broke", sapi.World.GetBlock(oldId), sel.Position); };
            api.Event.DidPlaceBlock += (p, oldId, sel, st) => { if (sel != null && p != null) PlayerBlock(p.PlayerName, p.PlayerUID, "placed", sapi.World.BlockAccessor.GetBlock(sel.Position), sel.Position); };
            api.Event.OnEntityDespawn += (e, why) => { foreach (ClaudeBotSystem b in All()) b.EntityGone(e, why); };
            api.Event.OnEntityDeath += (e, src) =>
            {
                foreach (ClaudeBotSystem b in All()) b.EntityDied(e, src);
                // An animal of a wary village killed by a player, seen by one of its residents (Wary.cs).
                if (WaryRules.On && !(e is EntityPlayer) && src?.GetCauseEntity() is EntityPlayer killer && killer.Player is IServerPlayer kp)
                    foreach (ClaudeBotSystem b in All()) if (b.WaryAnimalHit(e, kp, true)) break;
            };
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, () => { foreach (ClaudeBotSystem b in All()) b.WorldRuns(false); });
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, WriteLayableList);      // what the game lays on the ground (Layable.cs)
            api.Event.ServerRunPhase(EnumServerRunPhase.Shutdown, FileWriter.Flush);      // the states not written yet (FolderWatch.cs)
            // Removed from the list while out of the world with its things, and the server stopped before it left them.
            // And removed in the admin panel while the server was off (11.11: «удалять их даже когда сервер
            // выключен» — the panel marks it «removing» in bots.json): it goes as a "remove" order would have done it.
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, () =>
            {
                foreach (ClaudeBotSystem b in All())
                {
                    if (!b.Def.Removing) continue;
                    if (b.HoldsThings) b.ComeBackToGo();
                    else if (b.InWorld) Forget(b, "removed while the server was off");
                    else if (b.EverSpawned)
                    {
                        b.Stop("being removed");
                        b.LoadAroundLastPos();      // its body goes as soon as its chunk loads (OnEntityAppears)
                    }
                    else Forget(b, "removed while the server was off (it never was in the world)");
                }
                Changed();                          // the marks of panel-pending.json kept in the save and in bots.json
            });
            // Chat tabs (Talk.cs): a player group per bot, once the engine's groups are there; then one per place, a village
            // or the player's base (PlaceChat.cs).
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, () => { ChatTabs.Init(sapi); foreach (ClaudeBotSystem b in All()) b.SetUpTab(); PlacesInit(); });
            api.Event.OnPlayerInteractEntity += OnInteract;
            // NowPlaying, not PlayerJoin: a client still loading the world gets no lines (12.11: letters to the elder were
            // «told» while his game loaded and lost).
            api.Event.PlayerNowPlaying += p => sapi.Event.RegisterCallback(dt => { foreach (ClaudeBotSystem b in All()) b.PlayerCame(p); }, 2000);
            RegisterCommand(api);
            // (EachBot: what a bot's tick changes in a store is its own deed in the store journal, StoreJournal.cs)
            // Each listener marked for the watcher of the main thread (TickWatch.cs: 24.11 «Тест-100» ticks of 50–120 s).
            TickWatch.Start(api);
            api.Event.RegisterGameTickListener(dt => { TickWatch.Begin("orders"); try { TickWatch.Part("manager folder"); PollOrders(); EachBot(b => b.TickOrders(dt)); } finally { TickWatch.End(); } }, 200);
            api.Event.RegisterGameTickListener(dt => { TickWatch.Begin("jobs"); try { EachBot(b => b.TickJobs(dt)); } finally { TickWatch.End(); } }, 50);
            api.Event.RegisterGameTickListener(dt => { TickWatch.ServerTick(dt); TickWatch.Bots = bots.Count; TickWatch.Begin("physics"); try { EachBot(b => b.TickPhysics(dt)); } finally { TickWatch.End(); } }, 1);
            api.Event.RegisterGameTickListener(dt => { TickWatch.Begin("second"); try { EachBot(b => b.TickSecond(dt)); } finally { TickWatch.End(); } }, 1000);
            api.Event.RegisterGameTickListener(dt => { TickWatch.Begin("as a player"); try { AsPlayerTick(); } catch (Exception e) { sapi.Logger.Warning("[ClaudeBot] as a player: " + e.Message); } finally { TickWatch.End(); } }, 50);
            // The creatures round the residents' pits, traps and hen boxes live while a resident is about (Livestock.cs).
            api.Event.RegisterGameTickListener(dt => { TickWatch.Begin("livestock"); try { ClaudeBotSystem.LivestockSecond(sapi, All()); } finally { TickWatch.End(); } }, 1000);
            api.Logger.Notification("[ClaudeBot] " + ClaudeBotSystem.Version + ", bots' orders in " + inDir);
        }

        // Bot 1's files of old at the data folder's root and where they go in claudebots/1/ (28.11, stage Б2 of the cleanup:
        // «логику бот 1 можешь чистить, сейчас у нас много ботов»). The same moves in claudebot/ctl.py move_first_bot_files.
        static readonly string[][] FirstBotFiles =
        {
            new[] { "claudebot-in", "in" },
            new[] { "claudebot-plans", "plans" },
            new[] { "claudebot-events.jsonl", "events.jsonl" },
            new[] { "claudebot-events.jsonl.old", "events.jsonl.old" },
            new[] { "claudebot-state.json", "state.json" },
            new[] { "claudebot-state.forestry.json", "state.forestry.json" },
            new[] { Path.Combine("brain", "recent-orders.json"), Path.Combine("brain", "recent-orders.json") },  // ctl.py beside claudebot-in
        };

        /// <summary>
        /// Moves bot 1's files of old (claudebot-in/, claudebot-events.jsonl, claudebot-state.json…) from the data folder's
        /// root into claudebots/1/, where every other bot keeps its own. Once: with none of them left at the root it does
        /// nothing. Nothing is overwritten: a file whose new place is taken goes to claudebots/1/from-root/; a folder's files
        /// join the new folder one by one, the same way.
        /// </summary>
        internal static void MoveFirstBotFiles(string data, ILogger log)
        {
            string to = Path.Combine(data, "claudebots", "1");
            foreach (string[] f in FirstBotFiles)
            {
                string src = Path.Combine(data, f[0]), dst = Path.Combine(to, f[1]);
                try
                {
                    if (Directory.Exists(src))
                    {
                        Directory.CreateDirectory(dst);
                        foreach (string file in Directory.GetFiles(src)) MoveAside(file, Path.Combine(dst, Path.GetFileName(file)), to);
                        foreach (string sub in Directory.GetDirectories(src))
                        {
                            string d2 = Path.Combine(dst, Path.GetFileName(sub));
                            if (!Directory.Exists(d2)) Directory.Move(sub, d2);
                            else
                            {
                                string aside = Unused(Path.Combine(to, "from-root", f[1] + "-" + Path.GetFileName(sub)));
                                Directory.CreateDirectory(Path.GetDirectoryName(aside));
                                Directory.Move(sub, aside);
                            }
                        }
                        Directory.Delete(src, false);
                    }
                    else if (File.Exists(src)) MoveAside(src, dst, to);
                    else continue;
                    log?.Notification("[ClaudeBot] bot 1: " + f[0] + " moved to claudebots/1/" + f[1]);
                }
                catch (Exception e)
                {
                    log?.Warning("[ClaudeBot] bot 1: cannot move " + f[0] + " to claudebots/1: " + e.Message);
                }
            }
            try
            {
                string brain = Path.Combine(data, "brain");
                if (Directory.Exists(brain) && Directory.GetFileSystemEntries(brain).Length == 0) Directory.Delete(brain);
            }
            catch { }
        }

        static void MoveAside(string src, string dst, string botDir)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(dst));
            if (!File.Exists(dst)) { File.Move(src, dst); return; }
            string aside = Unused(Path.Combine(botDir, "from-root", Path.GetFileName(dst)));
            Directory.CreateDirectory(Path.GetDirectoryName(aside));
            File.Move(src, aside);
        }

        static string Unused(string path)
        {
            if (!File.Exists(path) && !Directory.Exists(path)) return path;
            for (int i = 2; ; i++)
            {
                string p = path + "." + i;
                if (!File.Exists(p) && !Directory.Exists(p)) return p;
            }
        }

        // A copy, as a tick may add or remove bots; made once per change of the list, not at every call (28.11, stage Г: the
        // every-tick listeners called it ~100 times a second). Whoever holds a copy keeps it as it was: a change makes a new one.
        ClaudeBotSystem[] allNow;
        ClaudeBotSystem[] All() => allNow ?? (allNow = bots.ToArray());

        internal ClaudeBotSystem[] Bots => All();

        void Log(string s) => sapi.Logger.Notification("[ClaudeBot] " + s);

        // ---- the list, kept in the savegame ----

        void LoadList()
        {
            var defs = new List<BotDef>();
            try
            {
                byte[] data = sapi.WorldManager.SaveGame.GetData("claudebot-list");
                if (data != null)
                {
                    JObject m = JObject.Parse(Encoding.UTF8.GetString(data));
                    nextId = (int?)m["next"] ?? 2;
                    HungerScale = BotDef.HungerScaleArg(m["hungerScale"]) ?? 1;
                    Permadeath = m["permadeath"] != null && m["permadeath"].Type == JTokenType.Boolean && (bool)m["permadeath"];
                    // On unless the admin turned it off (28.11: «житель как игрок … теперь нормальный функционал»). A list
                    // saved before that («asPlayer» missing) had it off by the default of then: turned on once.
                    HostileToBots = m["asPlayer"] == null || ((bool?)m["hostileToBots"] ?? true);
                    if (m["asPlayer"] == null && m["hostileToBots"] != null && !(bool)m["hostileToBots"])
                        sapi.Logger.Notification("[ClaudeBot] residents are players to the world now by default: the switch turned on (the admin panel can turn it off)");
                    if (m["bots"] is JArray arr) foreach (JToken t in arr) if (t is JObject o) defs.Add(BotDef.FromJson(o));
                }
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot read the list of bots: " + e.Message);
            }
            // A new world starts with no bots: the admin makes them (11.11: «зачем ты вообще создал базового
            // первого бота Клода? — убери»; until then a world with no list got bot 1 «Клод» of the project's first days).
            // What the admin panel did while the server was off (11.11: «удалять ботов, даже когда сервер
            // выключен»): claudebots/panel-pending.json {"remove": [ids]} — marked «removing» here, gone at RunGame.
            try
            {
                string pending = Path.Combine(dir, "panel-pending.json");
                if (File.Exists(pending))
                {
                    JObject p = JObject.Parse(File.ReadAllText(pending));
                    if (p["remove"] is JArray rm)
                        foreach (JToken t in rm)
                            foreach (BotDef d in defs)
                                if (d.Id == (int)t && !d.Removing)
                                {
                                    d.Removing = true;
                                    sapi.Logger.Notification("[ClaudeBot] bot " + d.Id + " " + d.Name + ": removed in the panel while the server was off");
                                }
                    File.Delete(pending);
                }
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] panel-pending.json: " + e.Message.Replace("{", "{{").Replace("}", "}}"));
            }
            foreach (BotDef d in defs)
            {
                if (d.Id >= nextId) nextId = d.Id + 1;
                var b = new ClaudeBotSystem();
                b.Init(sapi, d, this);
                bots.Add(b);
                allNow = null;
            }
            listLoaded = true;
            // Bots from before the chat colours get theirs now, in the order of their numbers.
            bool coloured = false;
            foreach (ClaudeBotSystem b in bots)
            {
                if (b.Def.Color != null) continue;
                b.Def.Color = FreeColor(b);
                coloured = true;
            }
            if (coloured) SaveList();
            foreach (Entity e in waiting) OnEntityAppears(e);
            waiting.Clear();
            WriteList();
            Log(bots.Count + " bot(s): " + Names());
        }

        string Names()
        {
            var sb = new StringBuilder();
            foreach (ClaudeBotSystem b in bots) sb.Append(sb.Length > 0 ? ", " : "").Append(b.Def.Id).Append(' ').Append(b.Def.Name);
            return sb.ToString();
        }

        void SaveList()
        {
            var arr = new JArray();
            foreach (ClaudeBotSystem b in bots) arr.Add(b.Def.ToJson());
            var m = new JObject { ["next"] = nextId, ["hungerScale"] = HungerScale, ["permadeath"] = Permadeath, ["hostileToBots"] = HostileToBots, ["asPlayer"] = 2, ["bots"] = arr };
            sapi.WorldManager.SaveGame.StoreData("claudebot-list", Encoding.UTF8.GetBytes(m.ToString(Formatting.None)));
        }

        void SaveAll()
        {
            foreach (ClaudeBotSystem b in All()) b.Save();
            SaveList();
        }

        /// <summary>claudebots/bots.json: the bots and where their files are (paths relative to the data folder).</summary>
        internal void WriteList()
        {
            try
            {
                // The dead (permadeath) are listed apart: every tool reading «bots» (the agents, the routine, Life, the
                // overseer…) has them gone at once; the admin panel reads «dead» for their cards and records.
                var arr = new JArray();
                var dead = new JArray();
                foreach (ClaudeBotSystem b in bots)
                {
                    JObject o = b.Def.ToJson();
                    o["in"] = b.Rel(b.InDir);
                    o["events"] = b.Rel(b.EventsPath);
                    o["state"] = b.Rel(b.StatePath);
                    if (b.Def.Dead)
                    {
                        o["deadFile"] = b.Rel(b.DeadPath);
                        dead.Add(o);
                    }
                    else arr.Add(o);
                }
                var m = new JObject { ["ts"] = Math.Round(Now(), 2), ["ver"] = ClaudeBotSystem.Version, ["hungerScale"] = HungerScale,
                    ["permadeath"] = Permadeath, ["hostileToBots"] = HostileToBots, ["bots"] = arr, ["dead"] = dead };
                if (worldWhy != null) m["hostileWhy"] = worldWhy;       // the switch cannot work (AsPlayer.cs)
                string tmp = listPath + ".tmp";
                File.WriteAllText(tmp, m.ToString(Formatting.Indented));
                File.Move(tmp, listPath, true);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write bots.json: " + e.Message);
            }
        }

        /// <summary>A bot's name, look or brain changed: the list is saved and rewritten.</summary>
        internal void Changed()
        {
            SaveList();
            WriteList();
        }

        // ---- the world kept loaded: a column goes when no bot needs it ----

        readonly Dictionary<long, List<ClaudeBotSystem>> holders = new Dictionary<long, List<ClaudeBotSystem>>();

        internal void Hold(long column, ClaudeBotSystem b)
        {
            List<ClaudeBotSystem> l;
            if (!holders.TryGetValue(column, out l)) holders[column] = l = new List<ClaudeBotSystem>();
            if (!l.Contains(b)) l.Add(b);
        }

        /// <summary>The bot lets go of a column; true when no bot holds it any more.</summary>
        internal bool Let(long column, ClaudeBotSystem b)
        {
            List<ClaudeBotSystem> l;
            if (!holders.TryGetValue(column, out l)) return true;
            l.Remove(b);
            if (l.Count > 0) return false;
            holders.Remove(column);
            return true;
        }

        /// <summary>Whether some bot keeps this column loaded (ZoneSurvey lets go only of the ones no bot holds).</summary>
        internal bool Holds(long column)
        {
            List<ClaudeBotSystem> l;
            return holders.TryGetValue(column, out l) && l.Count > 0;
        }

        /// <summary>
        /// An item some bot threw to a player or dropped on purpose: no bot picks it up for a while, except
        /// the bot it was thrown to.
        /// </summary>
        internal bool LeftAlone(Entity item, ClaudeBotSystem asker)
        {
            foreach (ClaudeBotSystem b in bots) if (b.KeepsOff(item, asker)) return true;
            return false;
        }

        // Where players died lately: their things lie there for them (10.10 19:48 Добрыня, going for a backpack, picked
        // up all the player had dropped: iron tools, spears, a lantern). x, y, z, unix time.
        readonly List<double[]> playerDeaths = new List<double[]>();

        void OnPlayerDeath(IServerPlayer p, DamageSource src)
        {
            if (p?.Entity == null) return;
            var pos = p.Entity.ServerPos;
            playerDeaths.Add(new[] { pos.X, pos.Y, pos.Z, DateTimeOffset.UtcNow.ToUnixTimeSeconds() });
            if (playerDeaths.Count > 32) playerDeaths.RemoveAt(0);
        }

        /// <summary>
        /// A thing no bot picks up on its own: lying where a player died in the last 3 hours, or thrown down by a player
        /// who is not by the bot now (a player throwing something to the bot stands near it).
        /// </summary>
        internal bool PlayersThing(EntityItem item, Entity bot)
        {
            Vec3d at = item.ServerPos.XYZ;
            double now = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
            foreach (double[] d in playerDeaths)
                if (now - d[3] < 3 * 3600 && Math.Abs(d[0] - at.X) <= 6 && Math.Abs(d[2] - at.Z) <= 6 && Math.Abs(d[1] - at.Y) <= 4) return true;
            string uid = item.ByPlayerUid;
            if (string.IsNullOrEmpty(uid)) return false;
            IPlayer thrower = sapi.World.PlayerByUid(uid);
            return thrower?.Entity == null || bot == null || thrower.Entity.ServerPos.DistanceTo(bot.ServerPos) > 8;
        }

        /// <summary>The bot that threw this item to that bot (a gift), or null.</summary>
        internal ClaudeBotSystem GiftFrom(Entity item, ClaudeBotSystem to)
        {
            foreach (ClaudeBotSystem b in bots) if (b != to && b.Gives(item, to)) return b;
            return null;
        }

        // ---- bodies ----

        void OnEntityAppears(Entity e)
        {
            if (!(e is EntityPlayerBot) || e.Attributes.GetString("claudebot") == null) return;
            if (!listLoaded)
            {
                if (!waiting.Contains(e)) waiting.Add(e);
                return;
            }
            foreach (ClaudeBotSystem b in All())
            {
                if (!b.Claims(e)) continue;
                b.EntityAppears(e);
                if (b.Def.Removing) sapi.Event.RegisterCallback(dt => Forget(b, "removed earlier, its body has just loaded"), 1500);
                return;
            }
            Log("a bot body with no bot in the list (id " + e.Attributes.GetInt("claudebotId", 1) + ", entity " + e.EntityId + ") left as it is");
        }

        // ---- orders for the manager ----

        FolderWatch ordersIn;       // claudebots/in

        void PollOrders()
        {
            if (ordersIn == null)                   // looked at when something came (FolderWatch.cs)
            {
                ordersIn = new FolderWatch(inDir);
                if (!ordersIn.Watched) Log("no folder watcher: the order folders are listed at every poll, as before");
            }
            foreach (string[] f in ordersIn.Take())
            {
                string text = f[1];
                string id = "?", verb = "";
                try
                {
                    JObject o = JObject.Parse(text);
                    id = (string)o["id"] ?? "?";
                    verb = (string)o["do"] ?? "";
                    if (!listLoaded) throw new TaskFail("the world is not loaded yet");
                    JObject res = Order(verb, o);
                    res["type"] = "task";
                    res["id"] = id;
                    res["do"] = verb;
                    res["state"] = "ok";
                    Emit(res);
                }
                catch (TaskFail fail)
                {
                    Emit(new JObject { ["type"] = "task", ["id"] = id, ["do"] = verb, ["state"] = "failed", ["msg"] = fail.Message,
                        ["reason"] = fail.Reason ?? ClaudeBotSystem.FailReason(fail.Message) });
                }
                catch (Exception e)
                {
                    sapi.Logger.Warning("[ClaudeBot] manager order " + verb + " failed: " + e);
                    Emit(new JObject { ["type"] = "task", ["id"] = id, ["do"] = verb, ["state"] = "failed", ["msg"] = "error: " + e.Message, ["reason"] = "other" });
                }
            }
        }

        JObject Order(string verb, JObject o)
        {
            switch (verb)
            {
                case "list":
                    {
                        var arr = new JArray();
                        foreach (ClaudeBotSystem b in bots)
                        {
                            JObject j = b.Def.ToJson();
                            j["inWorld"] = b.InWorld;
                            arr.Add(j);
                        }
                        return new JObject { ["bots"] = arr };
                    }
                case "create":
                    return Create(o);
                case "chat":                // a line to everyone from the admin panel, heard by every bot (Talk.cs)
                    return PanelChat(o);
                case "box":                 // the buildings' boxes, looked over by the mod (Buildings.cs)
                    return BuildingBoxes.Of(sapi).Order(o);
                case "hostileToBots":       // residents are players to the world (the admin panel's switch; AsPlayer.cs)
                    return HostileOrder(o);
                case "hungerScale":         // every bot's hunger pace at once (the admin panel's «Расход еды НПС»)
                    {
                        HungerScale = BotDef.HungerScaleArg(o["value"]) ?? 1;
                        foreach (ClaudeBotSystem b in bots) b.HungerRateChanged();
                        Changed();
                        return new JObject { ["hungerScale"] = HungerScale, ["msg"] = "bots get hungry at " + HungerScale + " of a player's pace" };
                    }
                case "permadeath":          // a resident's death is final (the admin panel's «Пермасмерть»)
                    {
                        bool? on = BotDef.BoolArg(o["value"], "value");
                        if (on == null) throw new TaskFail("permadeath value=true|false");
                        Permadeath = on.Value;
                        Changed();
                        return new JObject { ["permadeath"] = Permadeath, ["msg"] = Permadeath
                            ? "permadeath on: a resident who dies stays dead"
                            : "permadeath off: residents come back after a death (the dead stay dead until revived)" };
                    }
                case "revive":              // the admin brings a dead resident back (Permadeath.cs)
                    {
                        ClaudeBotSystem b = Find(o);
                        return new JObject { ["bot"] = b.Def.Id, ["msg"] = b.Revive() };
                    }
                case "remove":
                    {
                        ClaudeBotSystem b = Find(o);
                        if (b.Def.Dead && b.HasBody)
                        {
                            // A dead resident's body lies where it died: it goes with the record of the list.
                            b.RemoveBody();
                            Forget(b, "removed by order (dead)");
                            return new JObject { ["bot"] = b.Def.Id, ["msg"] = b.Def.Name + " is gone (dead; its record dead.json stays)" };
                        }
                        if (b.Def.Dead)
                        {
                            // Its body lies in a chunk that is not loaded: it goes when that loads; none came in 30 s (the
                            // body is gone from the world) — the record of the list goes all the same.
                            b.Def.Removing = true;
                            b.LoadAroundLastPos();
                            Changed();
                            sapi.Event.RegisterCallback(dt => { if (bots.Contains(b) && !b.HasBody) Forget(b, "removed by order (dead, no body loaded)"); }, 30000);
                            return new JObject { ["bot"] = b.Def.Id, ["msg"] = b.Def.Name + " is gone (dead; its record dead.json stays)" };
                        }
                        if (b.InWorld)
                        {
                            string msg = b.RemoveBody();
                            Forget(b, "removed by order");
                            return new JObject { ["bot"] = b.Def.Id, ["msg"] = b.Def.Name + " is gone: " + msg };
                        }
                        if (b.HoldsThings)
                        {
                            // Taken out of the world with its things: it comes back where it was last, leaves them there
                            // and goes (OnEntityAppears), as "remove" does to a bot in the world.
                            b.Def.Removing = true;
                            b.Stop("being removed");
                            b.ComeBackToGo();
                            Changed();
                            return new JObject { ["bot"] = b.Def.Id, ["msg"] = b.Def.Name + " will leave its things where it was last and go" };
                        }
                        if (b.EverSpawned)
                        {
                            // Its body is in a chunk that is not loaded: it goes when that chunk loads.
                            b.Def.Removing = true;
                            b.Stop("being removed");
                            b.LoadAroundLastPos();
                            Changed();
                            return new JObject { ["bot"] = b.Def.Id, ["msg"] = b.Def.Name + " will be removed as soon as its body loads" };
                        }
                        Forget(b, "removed by order (it never was in the world)");
                        return new JObject { ["bot"] = b.Def.Id, ["msg"] = b.Def.Name + " is gone" };
                    }
                case "set":
                    {
                        ClaudeBotSystem b = Find(o);
                        BotDef d = b.Def;
                        if (o["female"] != null) d.Female = (bool)o["female"];
                        if (o["brain"] != null)
                        {
                            string br = (string)o["brain"];
                            if (br != "agent" && br != "session" && br != "none") throw new TaskFail("brain is agent, session or none");
                            d.Brain = br;
                        }
                        if (o["model"] != null) d.Model = NullIfEmpty((string)o["model"]);
                        if (o["persona"] != null) d.Persona = NullIfEmpty((string)o["persona"]);
                        if (o["wander"] != null) d.Wander = (bool)o["wander"];
                        if (o["zone"] != null) d.Zone = BotDef.ZoneArg(o["zone"]);
                        if (o["wander"] != null || o["zone"] != null) b.LifeChanged();
                        if (o["color"] != null) d.Color = BotDef.ColorArg(o["color"]) ?? FreeColor(b);
                        if (o["aliases"] != null) d.Aliases = BotDef.AliasesArg(o["aliases"]);
                        if (o["hunger"] != null)
                        {
                            d.Hunger = BotDef.HungerArg(o["hunger"]) ?? 1;
                            b.HungerRateChanged();
                        }
                        JToken nightFree = o["nightFree"] ?? o["nightfree"];
                        if (nightFree != null) d.NightFree = BotDef.BoolArg(nightFree, "nightFree") ?? false;
                        if (o["look"] is JObject lk)
                        {
                            d.Look = lk;
                            b.ApplyLookNow();
                        }
                        if (o["name"] != null)
                        {
                            string nn = CheckName((string)o["name"], b);
                            b.SetName(nn);          // saves and calls Changed
                        }
                        Changed();
                        return new JObject { ["bot"] = d.Id, ["def"] = d.ToJson() };
                    }
            }
            throw new TaskFail("the manager knows list, create, remove, set; orders for a bot go to its own folder");
        }

        static string NullIfEmpty(string s) => string.IsNullOrWhiteSpace(s) ? null : s.Trim();

        ClaudeBotSystem Find(JObject o)
        {
            JToken t = o["bot"];
            if (t == null) throw new TaskFail("which bot? bot=<id or name>");
            int id;
            string s = ((string)t ?? "").Trim();
            foreach (ClaudeBotSystem b in bots)
            {
                if (int.TryParse(s, out id) ? b.Def.Id == id : string.Equals(b.Def.Name, s, StringComparison.OrdinalIgnoreCase)) return b;
            }
            throw new TaskFail("no bot " + s);
        }

        string CheckName(string name, ClaudeBotSystem self)
        {
            name = (name ?? "").Trim();
            if (name.Length < 2 || name.Length > 24) throw new TaskFail("a name of 2 to 24 letters, please");
            if (name.IndexOfAny("<>{}\"\\".ToCharArray()) >= 0) throw new TaskFail("no < > { } \" \\ in a name");
            foreach (ClaudeBotSystem b in bots)
            {
                if (b != self && string.Equals(b.Def.Name, name, StringComparison.OrdinalIgnoreCase)) throw new TaskFail("there is a bot called " + name + " already");
            }
            return name;
        }

        JObject Create(JObject o)
        {
            string name = CheckName((string)o["name"], null);
            bool female = (bool?)o["female"] ?? false;
            var d = new BotDef
            {
                Id = nextId++,
                Name = name,
                Female = female,
                Look = o["look"] as JObject ?? RandomLook(female),
                Brain = (string)o["brain"] ?? "agent",
                Model = NullIfEmpty((string)o["model"]),
                Persona = NullIfEmpty((string)o["persona"]),
                Created = Math.Round(Now()),
                Wander = (bool?)o["wander"] ?? true,
                Zone = BotDef.ZoneArg(o["zone"]),
                Color = BotDef.ColorArg(o["color"]),
                Hunger = BotDef.HungerArg(o["hunger"]) ?? 1,
                NightFree = BotDef.BoolArg(o["nightFree"] ?? o["nightfree"], "nightFree") ?? false,
            };
            if (d.Color == null) d.Color = FreeColor(null);
            if (d.Brain != "agent" && d.Brain != "session" && d.Brain != "none") throw new TaskFail("brain is agent, session or none");
            var b = new ClaudeBotSystem();
            b.Init(sapi, d, this);
            bots.Add(b);
            allNow = null;
            b.SetUpTab();
            Changed();
            Log("created bot " + d.Id + " " + d.Name);
            return new JObject { ["bot"] = d.Id, ["def"] = d.ToJson(), ["msg"] = "bot " + d.Id + " " + d.Name + " created; place it with a place or spawn order to it" };
        }

        void Forget(ClaudeBotSystem b, string why)
        {
            if (b.InWorld || (b.Def.Dead && b.HasBody)) b.RemoveBody();
            b.RemoveTab();
            b.Shutdown();
            bots.Remove(b);
            allNow = null;
            sapi.WorldManager.SaveGame.StoreData(b.MemoryKey, (byte[])null);
            Changed();
            Log("bot " + b.Def.Id + " " + b.Def.Name + " " + why);
            Emit(new JObject { ["type"] = "removed", ["bot"] = b.Def.Id, ["name"] = b.Def.Name, ["msg"] = why });
        }

        // ---- chat colours: each bot's lines in its own, players' as they are ----

        // Light enough to read on the game's dark chat, far enough apart to tell one bot from another.
        static readonly string[] ChatColors = { "#7fd3ff", "#f59bd4", "#b5f27a", "#ffb86b", "#ffe66d", "#a78bfa", "#6ee7c8", "#ff8a80" };

        /// <summary>The first colour of the palette no other bot has (after them all, the palette again by number).</summary>
        string FreeColor(ClaudeBotSystem self)
        {
            foreach (string c in ChatColors)
            {
                bool used = false;
                foreach (ClaudeBotSystem b in bots) if (b != self && b.Def.Color == c) used = true;
                if (!used) return c;
            }
            return ChatColors[bots.Count % ChatColors.Length];
        }

        // ---- looks ----

        static readonly string[] Skins = { "skin1", "skin2", "skin3", "skin4", "skin5", "skin6", "skin7", "skin8", "skin9", "skin10", "skin11", "skin12", "skin13", "skin14", "skin15", "skin16", "skin17", "skin18", "skin19", "skin20" };
        static readonly string[] Eyes = { "acid-green", "aquamarine", "azure", "bitter-lemon", "cadmium-orange", "citron", "dark-green", "forest-green", "goldenrod", "jade", "lavander", "malachite", "mantis", "midnight", "phthalo-blue", "purple", "sand", "sapphire" };
        static readonly string[] Voices = { "altoflute", "harmonica", "oboe", "clarinete", "accordion", "trumpet", "tuba" };
        static readonly string[] HairShort = { "short", "short-parted", "shortspiky", "short-trimmed", "messy", "classic", "combed", "balding", "kniaz", "layered" };
        static readonly string[] HairLong = { "longflowing", "longwithstrands", "mediumlength-bangs", "layered", "combed", "classic", "messy2", "dreadlocks" };
        static readonly string[] ExtraHim = { "none", "none", "none", "ponytail", "tiedback", "topknot", "vikingtopbraid" };
        static readonly string[] ExtraHer = { "none", "backbun", "braidedup", "neatbraid", "classicponytail", "ponytail", "sidebraids", "thicklongfrenchbraid", "vikingtopbraid", "topbun", "tiedback" };
        static readonly string[] Faces = { "kind", "grin", "smirk", "neutral", "serious" };
        static readonly string[] Beards = { "none", "brd-stubble", "brd-box05-anchor", "brd-box10-short", "brd-box20-full", "brd-chin15-goatee", "brd-full01-trimmedfull", "brd-full05-cleanfull", "brd-full10-shaggy", "brd-mut05-friendly", "brd-side05-sideburns", "brd-wisp10-wiseman" };
        static readonly string[] Mustaches = { "none", "none", "mst-line05-seargent", "mst-u01-horseshoe", "mst-walrus05-neat", "mst-whiskbroom" };
        static readonly string[] HairColors = { "eerieblack", "wheat", "ecru", "sanddune", "harvestgold", "cordovan", "rosewood", "russet", "liver", "oldburgundy", "lightgray", "silverchalice", "slategray" };

        /// <summary>A look of the game's own parts, unlike the other bots' hair (the admin panel offers its own choice).</summary>
        JObject RandomLook(bool female)
        {
            Random r = sapi.World.Rand;
            string Pick(string[] a) => a[r.Next(a.Length)];
            JObject look = null;
            for (int tries = 0; tries < 20; tries++)
            {
                look = new JObject
                {
                    ["baseskin"] = Pick(Skins),
                    ["eyecolor"] = Pick(Eyes),
                    ["underwear"] = female ? "leotard" : "breeches",
                    ["voicetype"] = Pick(Voices),
                    ["voicepitch"] = female ? (r.Next(2) == 0 ? "high" : "medium") : Pick(new[] { "verylow", "low", "medium" }),
                    ["hairbase"] = Pick(female ? HairLong : HairShort),
                    ["hairextra"] = Pick(female ? ExtraHer : ExtraHim),
                    ["facialexpression"] = Pick(Faces),
                    ["mustache"] = female ? "none" : Pick(Mustaches),
                    ["beard"] = female ? "none" : Pick(Beards),
                    ["haircolor"] = Pick(HairColors),
                };
                bool same = false;
                foreach (ClaudeBotSystem b in bots)
                {
                    JObject other = b.Def.Look ?? ClaudeBotSystem.FirstLook();
                    if ((string)other["hairbase"] == (string)look["hairbase"] && (string)other["haircolor"] == (string)look["haircolor"]) same = true;
                }
                if (!same) break;
            }
            return look;
        }

        // ---- chat: whom a line is for ----

        static readonly char[] Seps = " \t,.!?…:;-—\"'()«»".ToCharArray();
        static readonly string[] Endings = { "а", "у", "е", "ом", "ой", "ою", "ей", "ю", "я", "и", "ы", "ем", "ям", "ям" };

        internal static string Low(string s) => (s ?? "").ToLowerInvariant().Replace('ё', 'е');

        /// <summary>Whether a word is the name in some case: Клод, Клоду, Клодом; Мира, Миру, Мирой; Ратибор, Ратибору.</summary>
        internal static bool IsNameForm(string word, string name)
        {
            name = Low(name);
            word = word.TrimStart('@');
            if (name.Length < 2 || word.Length == 0) return false;
            if (word == name) return true;
            string stem = name;
            if (name.Length > 2 && "аяйьоеиы".IndexOf(name[name.Length - 1]) >= 0) stem = name.Substring(0, name.Length - 1);
            if (!word.StartsWith(stem, StringComparison.Ordinal)) return false;
            string end = word.Substring(stem.Length);
            return end.Length > 0 && Array.IndexOf(Endings, end) >= 0;
        }

        internal static string[] Words(string text) => Low(text).Split(Seps, StringSplitOptions.RemoveEmptyEntries);

        // The bots' own names and aliases as they are (lower case) → how many bots bear each; rebuilt when the list changes.
        readonly Dictionary<string, int> exactNames = new Dictionary<string, int>();
        int exactNamesOf = -1;
        double exactNamesAt = -1;

        /// <summary>
        /// Whether the word (lower case) is, as it is, the name or an alias of a bot other than `me` (24.11 «Тест-100»: «Велимира»
        /// — a woman of Аким's village — read as Велимир's genitive, so 121 of 190 failed hand-overs went to a namesake 1.5 km
        /// off; Мирослава / Мирослав the same). Such a word is that bot's name, never a case form of another's.
        /// </summary>
        internal bool IsOthersExactName(string word, ClaudeBotSystem me)
        {
            double now = sapi?.World?.ElapsedMilliseconds ?? 0;
            if (exactNamesOf != bots.Count || now - exactNamesAt > 30000)
            {
                exactNames.Clear();
                foreach (ClaudeBotSystem b in bots)
                    foreach (string n in b.ExactNames())
                    {
                        int c;
                        exactNames.TryGetValue(n, out c);
                        exactNames[n] = c + 1;
                    }
                exactNamesOf = bots.Count;
                exactNamesAt = now;
            }
            string w = Low(word).TrimStart('@');
            int count;
            if (!exactNames.TryGetValue(w, out count) || count == 0) return false;
            // the word is my own name too: it is not someone else's alone
            return !(me != null && me.IsCalled(w) && count == 1);
        }

        /// <summary>Whether a word names any of the bots (for stripping names from quick orders).</summary>
        internal bool IsAnyName(string word)
        {
            foreach (ClaudeBotSystem b in bots) if (b.AnswersTo(word)) return true;
            return false;
        }

        // A player's line in the general chat is heard by the bots this near them (10.11: «чтобы нпс слышали
        // игрока условно в 50 метрах, и реагировали на свое имя, или решали реагировать им или нет»): by name — the one
        // named; without a name — the nearest is the one it is for, the others near judge by its sense whether it is
        // theirs (10.10: keep quiet when it is not, ask when unsure). Farther off a bot hears it only while the talk with
        // it goes on (TalkOnMs) or, for «жители, …», when it lives in the speaker's village; the bot's tab and the
        // village's chat are heard at any distance as before. Lines from the admin panel (no place) — as before.
        const double HearRange = 50;
        const double Earshot = HearRange;
        const double MaybeRange = HearRange;
        const long TalkOnMs = 150000;

        /// <summary>Whether bot b hears the speaker's line in the general chat: near them, or talking with them just now.
        /// at null (the admin panel): every bot.</summary>
        bool Hears(ClaudeBotSystem b, Entity at, string speaker, long nowMs)
        {
            if (at == null) return true;
            if (b.InWorld && b.DistanceTo(at) <= HearRange) return true;
            long when;
            return speaker != null && b.TalksWith(speaker, out when) && nowMs - when < TalkOnMs;
        }

        // Words that speak to all the bots at once: «Деревенские, а чего вы стоите?», «Всем привет». Not «все»: it is
        // also «всё» («всё готово»), and a line about things would wake the whole village.
        static readonly string[] AllBotsWords = { "всем", "боты", "ботам", "деревенские", "деревенским", "жители", "жителям",
            "селяне", "селянам", "соседи", "соседям", "ребята", "народ" };

        /// <summary>Whether a word speaks to all the bots at once (also left out of quick orders: «Ребята, стоп»).</summary>
        internal static bool IsGroupWord(string word) => Array.IndexOf(AllBotsWords, word) >= 0;

        // Words that call everyone only as the line's first word (11.11: the elder's «люди за мной», «все за мной»
        // went to the one nearest bot): «Лука, все дрова отнеси» is still for Лука.
        // («слушайте все», «внимание всем»: 13.11 the player — the elder's «слушайте все, …» reached one bot as near-talk.)
        static readonly string[] FirstAllWords = { "все", "люди", "мужики", "парни", "братцы", "братва", "друзья", "девчата",
            "команда", "отряд", "эй", "слушайте", "послушайте", "внимание" };
        internal static bool IsFirstGroupWord(string word) => Array.IndexOf(FirstAllWords, word) >= 0;

        // «Всем», «ребята», «народ» a moment after a line naming several bots is for those few, not the whole world (17.10
        // 18:40 the player «Клод, Михаил: вы уже умеете…», 18:41 «Всем, для начала можете нарубить поленьев…» — Аве went
        // to chop, e169). The villagers' words (деревенские, жители, соседи, селяне) still mean everyone.
        static readonly string[] CompanyWords = { "всем", "ребята", "народ", "боты", "ботам" };
        const long CompanyMs = 180000;
        readonly Dictionary<string, KeyValuePair<long, ClaudeBotSystem[]>> lastNamed = new Dictionary<string, KeyValuePair<long, ClaudeBotSystem[]>>();

        // The player's conversation partner in the general chat (18.11 «Проба», the elder: «возьми кирку» after naming Гостомысл
        // went to four bots and Ульяна took it): the bot(s) the speaker last called BY NAME. A line without a name within
        // ChatMemory.WindowMs of that is for that bot alone while it still hears the speaker; the others near only overhear
        // it (toBot=false: logged, nobody wakes). And the bots the last nameless line reached get the next line too, as
        // "maybe", when it calls somebody else («я к Гостомыслу обращался»): to drop what they took. (ChatMemory.cs)
        readonly ChatMemory<ClaudeBotSystem> chatMemory = new ChatMemory<ClaudeBotSystem>();

        List<ClaudeBotSystem> Addressees(IServerPlayer p, string text, Dictionary<ClaudeBotSystem, string> why) =>
            Addressees(p.PlayerName, p.Entity, text, why, sapi.World.AllOnlinePlayers.Length == 1);

        /// <summary>FindAddressees and the speaker's memory of it: whom they called by name (the partner for the lines
        /// to come), whom their last nameless line reached (told too when the next line calls another bot).</summary>
        List<ClaudeBotSystem> Addressees(string speaker, Entity at, string text, Dictionary<ClaudeBotSystem, string> why, bool alone)
        {
            List<ClaudeBotSystem> res = FindAddressees(speaker, at, text, why, alone);
            if (speaker == null || res.Count == 0) return res;
            long nowMs = sapi.World.ElapsedMilliseconds;
            string first;
            why.TryGetValue(res[0], out first);
            if (first == "name")
            {
                chatMemory.Named(speaker, nowMs, res.ToArray());
                ClaudeBotSystem[] before = chatMemory.TakeNoName(speaker, nowMs);
                if (before != null)
                    foreach (ClaudeBotSystem b in before)
                    {
                        if (res.Contains(b) || !b.InWorld || b.Def.Removing || !Hears(b, at, speaker, nowMs)) continue;
                        res.Add(b);
                        why[b] = "maybe";
                    }
            }
            else if (first != "group")
                chatMemory.NoName(speaker, nowMs, res.ToArray());
            return res;
        }

        /// <summary>
        /// The bots a line is for, of those that hear it (Hears: within HearRange, or talking with the speaker just now):
        /// those it names; else, for «деревенские», «всем», «ребята»…, every bot that hears it and every resident of the
        /// speaker's village; else a bot within earshot of the speaker (the one they talked with last, else the nearest)
        /// and the others near as "maybe"; else the one the speaker talks with just now; else, with "@" first (or, from
        /// the panel, the speaker the only player online), the bot nearest to them. at: where the speaker stands, null for
        /// a line from the admin panel (every bot hears it). Before the nearest bot: the bot the speaker called by name
        /// within ChatMemory.WindowMs (chatMemory), if it still hears them.
        /// </summary>
        List<ClaudeBotSystem> FindAddressees(string speaker, Entity at, string text, Dictionary<ClaudeBotSystem, string> why, bool alone)
        {
            var res = new List<ClaudeBotSystem>();
            string[] words = Words(text);
            long nowMs = sapi.World.ElapsedMilliseconds;
            foreach (ClaudeBotSystem b in bots)
            {
                if (b.Def.Removing || !Hears(b, at, speaker, nowMs)) continue;
                foreach (string w in words) if (b.AnswersTo(w)) { res.Add(b); why[b] = "name"; break; }
            }
            if (res.Count > 1 && speaker != null) lastNamed[speaker] = new KeyValuePair<long, ClaudeBotSystem[]>(nowMs, res.ToArray());
            if (res.Count > 0) return res;
            bool everyone = false, company = true;
            foreach (string w in words)
                if (IsGroupWord(w))
                {
                    everyone = true;
                    if (Array.IndexOf(CompanyWords, w) < 0) company = false;
                }
            if (words.Length > 0 && IsFirstGroupWord(words[0]))
            {
                everyone = true;                    // «все за мной», «люди, сюда» (11.11)
                company = false;
            }
            if (everyone && speaker != null) chatMemory.Forget(speaker);        // a call to everyone ends the talk with one
            KeyValuePair<long, ClaudeBotSystem[]> named;
            if (everyone && company && speaker != null && lastNamed.TryGetValue(speaker, out named) && nowMs - named.Key < CompanyMs)
            {
                foreach (ClaudeBotSystem b in named.Value)
                {
                    if (!b.InWorld || b.Def.Removing || !(Hears(b, at, speaker, nowMs) || LivesWithPlayer(b, speaker))) continue;
                    res.Add(b);
                    why[b] = "group";
                }
                if (res.Count > 0)
                {
                    lastNamed[speaker] = new KeyValuePair<long, ClaudeBotSystem[]>(nowMs, named.Value);
                    return res;
                }
            }
            if (everyone)
            {
                // «Жители, …» — the bots near the speaker and those of the speaker's own village, not the whole world.
                foreach (ClaudeBotSystem b in bots)
                {
                    if (!b.InWorld || b.Def.Removing || !(Hears(b, at, speaker, nowMs) || LivesWithPlayer(b, speaker))) continue;
                    res.Add(b);
                    why[b] = "group";
                }
                if (res.Count > 0) return res;
            }
            // The partner takes a nameless line — but not «@…» (the nearest bot, as before) and not a question to anyone
            // («Кто нарубит дров?»: the nearest and the others near, as before).
            ClaudeBotSystem[] partner = speaker != null && !text.TrimStart().StartsWith("@") && !ChatWords.IsOpenQuestion(text)
                ? chatMemory.Partner(speaker, nowMs) : null;
            if (partner != null)
            {
                foreach (ClaudeBotSystem b in partner)
                {
                    if (!b.InWorld || b.Def.Removing || !Hears(b, at, speaker, nowMs)) continue;
                    res.Add(b);
                    why[b] = at == null ? "talk" : "near-talk";
                }
                if (res.Count > 0)
                {
                    chatMemory.Touch(speaker, nowMs);
                    return res;
                }
            }
            if (at != null)
            {
                ClaudeBotSystem pick = null;
                bool pickTalks = false;
                long pickAt = long.MinValue;
                double pickDist = double.MaxValue;
                foreach (ClaudeBotSystem b in bots)
                {
                    if (!b.InWorld || b.Def.Removing) continue;
                    double d = b.DistanceTo(at);
                    if (d > Earshot) continue;
                    long when;
                    bool talks = b.TalksWith(speaker, out when);
                    bool better = pick == null || (talks && !pickTalks) || (talks && pickTalks && when > pickAt) || (!talks && !pickTalks && d < pickDist);
                    if (!better) continue;
                    pick = b;
                    pickTalks = talks;
                    pickAt = when;
                    pickDist = d;
                }
                if (pick != null)
                {
                    res.Add(pick);
                    why[pick] = pickTalks ? "near-talk" : "near";
                }
                // The others near hear it too, as "maybe": theirs if its sense says so (no quick orders for them).
                foreach (ClaudeBotSystem b in bots)
                {
                    if (b == pick || !b.InWorld || b.Def.Removing || b.DistanceTo(at) > MaybeRange) continue;
                    res.Add(b);
                    why[b] = "maybe";
                }
                if (res.Count > 0) return res;
            }
            ClaudeBotSystem recent = null;
            long latest = long.MinValue;
            foreach (ClaudeBotSystem b in bots)
            {
                long when;
                if (b.InWorld && b.TalksWith(speaker, out when) && when > latest && (at == null || nowMs - when < TalkOnMs))
                {
                    latest = when;
                    recent = b;
                }
            }
            if (recent != null)
            {
                res.Add(recent);
                why[recent] = "talk";
                return res;
            }
            // «@…» still calls the nearest bot wherever it is; «the only player online» did so for any line — no more
            // when the player stands in the world (the 50 m of hearing), only for the admin panel's lines.
            if (text.TrimStart().StartsWith("@") || (alone && at == null))
            {
                ClaudeBotSystem near = null;
                double best = double.MaxValue;
                foreach (ClaudeBotSystem b in bots)
                {
                    if (!b.InWorld || b.Def.Removing) continue;
                    double d = at == null ? b.Def.Id : b.DistanceTo(at);
                    if (d < best) { best = d; near = b; }
                }
                if (near != null)
                {
                    res.Add(near);
                    why[near] = text.TrimStart().StartsWith("@") ? "at" : "nearest";
                }
            }
            return res;
        }

        /// <summary>
        /// chat from= text=: the admin panel's line to everyone, as if that player said it in the general chat: shown there
        /// ("PlayerA: …") and heard by every bot. Whom it is for is found as for a line in the game (Addressees): the bots
        /// it names, all of them for «деревенские», «всем», «ребята»…, the one the speaker talks with; with the speaker in
        /// the game, also the bot next to them; with one bot in the world, that bot. Those take it as said to them and
        /// answer the speaker privately (Talk.cs: in the bot's tab, or in the panel when they are not in the game). Not an
        /// /announce, which no bot hears.
        /// </summary>
        JObject PanelChat(JObject o)
        {
            string text = ((string)o["text"] ?? "").Trim();
            if (text.Length == 0) throw new TaskFail("text= what to say");
            if (text.Length > 500) text = text.Substring(0, 500);
            string from = ((string)o["from"] ?? "").Trim();
            if (from.Length == 0) from = "Админ";
            // «Смотритель, …» from the panel too goes to the overseer alone, not to the chat and the bots (OverseerInbox.cs).
            string toOverseer;
            if (OverseerInbox.Addressed(text, out toOverseer))
            {
                IServerPlayer writer = null;
                foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
                    if (string.Equals(pl.PlayerName, from, StringComparison.OrdinalIgnoreCase)) writer = pl as IServerPlayer;
                string answer = OverseerInbox.Record(sapi, from, writer != null ? writer.PlayerUID : null,
                    writer != null && writer.Entity != null ? writer.Entity.ServerPos.XYZ : null, toOverseer, "panel");
                return new JObject { ["msg"] = answer, ["to"] = new JArray(), ["overseer"] = true };
            }
            // place=: into the chat of a village or the base, heard by the bots who live there alone (PlaceChat.cs).
            if (o["place"] != null && o["place"].Type != JTokenType.Null) return PlacePanelChat(o["place"], from, text);
            string esc = text.Replace("<", "&lt;").Replace(">", "&gt;");
            sapi.SendMessageToGroup(GlobalConstants.GeneralChatGroup, "<strong>" + from.Replace("<", "&lt;").Replace(">", "&gt;") + ":</strong> " + esc,
                EnumChatType.OthersMessage, "from: 0,withoutPrefix:" + esc);
            sapi.Logger.Chat("0 | " + (from + ": " + text).Replace("{", "{{").Replace("}", "}}"));
            IServerPlayer speaker = null;
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
                if (string.Equals(pl.PlayerName, from, StringComparison.OrdinalIgnoreCase)) speaker = pl as IServerPlayer;
            var why = new Dictionary<ClaudeBotSystem, string>();
            List<ClaudeBotSystem> to = speaker != null ? Addressees(speaker, text, why) : Addressees(from, null, text, why, false);
            if (to.Count == 0)
            {
                ClaudeBotSystem only = null;
                int inWorld = 0;
                foreach (ClaudeBotSystem b in bots) if (b.InWorld && !b.Def.Removing) { inWorld++; only = b; }
                if (inWorld == 1) { to.Add(only); why[only] = "only"; }
            }
            long line = NextLine();
            var said = new List<string>();
            foreach (ClaudeBotSystem b in All())
            {
                string w;
                why.TryGetValue(b, out w);
                b.HearPanelLine(from, text, to.Contains(b), w, line);
                if (to.Contains(b)) said.Add(b.Def.Name);
            }
            return new JObject
            {
                ["msg"] = "said in the general chat; " + (said.Count == 0 ? "for no bot (name one, or say «деревенские»)" : "for " + string.Join(", ", said.ToArray())),
                ["to"] = new JArray(said.ToArray())
            };
        }

        // One number for a player's line in every bot's copy of it (the panel's chat joins them by it): the time in
        // milliseconds and a count, unique across restarts.
        long lastLine;

        internal long NextLine()
        {
            long n = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() * 10;
            lastLine = Math.Max(n, lastLine + 1);
            return lastLine;
        }

        /// <summary>A player's line in the general chat for the players within HearRange: their own shown back to them, the
        /// others near get it as a player's line; nobody near — a grey note that only the residents and nobody else heard.</summary>
        void NearChat(IServerPlayer from, string message, string data, string text)
        {
            int heard = 0;
            Vec3d at = from.Entity.ServerPos.XYZ;
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
            {
                var p = pl as IServerPlayer;
                if (p == null || p.ConnectionState != EnumClientState.Playing) continue;
                if (p == from)
                {
                    p.SendMessage(GlobalConstants.GeneralChatGroup, message, EnumChatType.OwnMessage, data);
                    continue;
                }
                if (p.Entity == null || p.Entity.ServerPos.Dimension != from.Entity.ServerPos.Dimension
                    || p.Entity.ServerPos.XYZ.DistanceTo(at) > HearRange) continue;
                p.SendMessage(GlobalConstants.GeneralChatGroup, message, EnumChatType.OthersMessage, data);
                heard++;
            }
            if (heard == 0 && sapi.World.AllOnlinePlayers.Length > 1)
                from.SendMessage(GlobalConstants.GeneralChatGroup, "<font color=\"#a0a0a0\"><i>игроки дальше " + (int)HearRange
                    + " м не слышат; на весь сервер — «!» в начале строки</i></font>", EnumChatType.OthersMessage, "from: 0");
            sapi.Logger.Chat("0 | " + (from.PlayerName + ": " + text).Replace("{", "{{").Replace("}", "}}"));
        }

        void OnChat(IServerPlayer byPlayer, int channelId, ref string message, ref string data, BoolRef consumed)
        {
            try
            {
                string text = message;
                int k = data == null ? -1 : data.IndexOf("withoutPrefix:", StringComparison.Ordinal);
                if (k >= 0) text = data.Substring(k + "withoutPrefix:".Length);
                text = ClaudeBotSystem.Unescape(text);
                // A word to the Смотритель (the overseer, not a bot), in the general chat or in a bot's tab, is the system's:
                // taken out of the chat, nobody else sees it, no bot hears it; into its inbox (OverseerInbox.cs).
                string toOverseer;
                if (OverseerInbox.Addressed(text, out toOverseer))
                {
                    consumed.value = true;
                    OverseerInbox.FromChat(sapi, byPlayer, channelId, message, data, toOverseer);
                    return;
                }
                // A line in a bot's own tab is for that bot alone: not passed round the group, not heard by the others.
                if (channelId > 0)
                {
                    foreach (ClaudeBotSystem b in All())
                    {
                        if (b.TabId != channelId) continue;
                        chatMemory.Forget(byPlayer.PlayerName);       // a word in that bot's tab: it is who they talk with now
                        consumed.value = true;
                        if (b.Def.Dead) return;     // the dead hear nothing (Permadeath.cs)
                        b.HearInTab(byPlayer, message, data, text);
                        return;
                    }
                    // The chat of a village or the base: the game passes the line round the group itself (not consumed), only
                    // the bots who live there hear it (PlaceChat.cs).
                    if (PlaceLine(byPlayer, channelId, text)) return;
                }
                // The general chat is heard within HearRange, as the residents hear it (11.11: «чтобы сообщения
                // между игроками были видны на те же 50»): the line is taken out of the game's broadcast and given to the
                // players near; «!» first — a shout to the whole server, as before.
                if (channelId == GlobalConstants.GeneralChatGroup && byPlayer.Entity != null && !text.TrimStart().StartsWith("!"))
                {
                    consumed.value = true;
                    NearChat(byPlayer, message, data, text);
                }
                var why = new Dictionary<ClaudeBotSystem, string>();
                List<ClaudeBotSystem> to = Addressees(byPlayer, text, why);
                long line = NextLine();
                foreach (ClaudeBotSystem b in All())
                {
                    if (b.Def.Dead) continue;       // the dead hear nothing (Permadeath.cs)
                    string w;
                    why.TryGetValue(b, out w);
                    b.HearChat(byPlayer, channelId, text, to.Contains(b), false, w, line);
                }
            }
            catch (Exception ex)
            {
                sapi.Logger.Warning("[ClaudeBot] chat handler: " + ex);
            }
        }

        /// <summary>
        /// A player clicks a bot: a right click opens the bot's chat tab (Talk.cs), a right click holding Shift hands the
        /// thing in hand to the bot, a left click is a blow (the bot remembers it, Deals.cs).
        /// </summary>
        void OnInteract(Entity entity, IPlayer byPlayer, ItemSlot slot, Vec3d hitPosition, int mode, ref EnumHandling handling)
        {
            try
            {
                var p = byPlayer as IServerPlayer;
                if (p == null) return;
                foreach (ClaudeBotSystem b in All())
                {
                    if (!b.Claims(entity)) continue;
                    EntityControls c = p.Entity == null ? null : p.Entity.Controls;
                    if (mode == (int)EnumInteractMode.Attack) b.HitBy(p);
                    else if (slot != null && !slot.Empty && c != null && (c.ShiftKey || c.Sneak)) b.HandOver(p, slot);
                    else b.OpenTab(p);
                    return;
                }
                // A blow at an animal of a wary village, seen by one of its residents (Wary.cs): a misdeed.
                if (mode == (int)EnumInteractMode.Attack && WaryRules.On && !(entity is EntityPlayer))
                    foreach (ClaudeBotSystem b in All()) if (b.WaryAnimalHit(entity, p, false)) break;
            }
            catch (Exception ex)
            {
                sapi.Logger.Warning("[ClaudeBot] interact: " + ex);
            }
        }

        /// <summary>/cb: what the links in a bot's tab run ([Оплатить], [Торговля]...): /cb verb bot [arg].</summary>
        void RegisterCommand(ICoreServerAPI api)
        {
            CommandArgumentParsers parsers = api.ChatCommands.Parsers;
            api.ChatCommands.Create("cb")
                .WithDescription("Bots: deals and trade in a bot's chat tab (the links there run it)")
                .RequiresPrivilege(Privilege.chat)
                .RequiresPlayer()
                .WithArgs(parsers.Word("verb"), parsers.Int("bot"), parsers.OptionalWord("arg"))
                .HandleWith(OnCommand);
            try
            {
                OverseerInbox.RegisterCommands(api);        // /смотритель, /watch: a word to the overseer
            }
            catch (Exception e)
            {
                api.Logger.Warning("[ClaudeBot] the overseer's command: " + e.Message.Replace("{", "{{").Replace("}", "}}"));
            }
            try
            {
                VillageCommand.RegisterCommands(api);       // /деревня, /village: the elder lays the village's point
            }
            catch (Exception e)
            {
                api.Logger.Warning("[ClaudeBot] the village command: " + e.Message.Replace("{", "{{").Replace("}", "}}"));
            }
        }

        TextCommandResult OnCommand(TextCommandCallingArgs args)
        {
            var p = args.Caller.Player as IServerPlayer;
            string verb = (string)args[0];
            int id = (int)args[1];
            string arg = args[2] as string;     // (args.Parsers is a List: out of the mod compiler's reach)
            ClaudeBotSystem b = null;
            foreach (ClaudeBotSystem x in All()) if (x.Def.Id == id) b = x;
            if (p == null || b == null) return TextCommandResult.Error("no such bot: " + id);
            int n;
            int.TryParse(arg ?? "", out n);
            try
            {
                switch (verb)
                {
                    case "pay": b.PayDeal(p, n); break;
                    case "cancel": b.CancelDealBy(p, n); break;
                    case "trade": b.ShowTrade(p); break;
                    case "order": b.OrderOffer(p, arg); break;
                    case "sell": b.SellWant(p, arg); break;
                    case "talk": b.OpenTab(p); break;
                    default: return TextCommandResult.Error("/cb pay|cancel|trade|order|sell|talk <bot> [arg]");
                }
            }
            catch (Exception ex)
            {
                sapi.Logger.Warning("[ClaudeBot] /cb " + verb + ": " + ex);
                return TextCommandResult.Error("something went wrong");
            }
            return TextCommandResult.Success();
        }

        /// <summary>
        /// A bot said a line aloud: the other bots within earshot (ClaudeBotSystem.VoiceRange) hear it, those further off
        /// hear nothing (to talk to a bot anywhere, a bot tells it privately: Talk.cs TellBot). It is for the bots it names, or
        /// for all of them near when it speaks to all («Всем», «Ребята»… among its first words); the rest only overhear it (a
        /// note in their events that wakes no agent). No quick orders between bots. Returns the names of the bots that heard it.
        /// </summary>
        internal List<string> BotSaidAloud(ClaudeBotSystem from, string text, long line)
        {
            var heard = new List<string>();
            string[] words = Words(text);
            bool all = ClaudeBotSystem.ToAll(text);
            foreach (ClaudeBotSystem b in All())
            {
                if (b == from || !b.InWorld || b.Def.Removing || b.DistanceToBot(from) > ClaudeBotSystem.VoiceRange) continue;
                bool named = false;
                foreach (string w in words) if (b.AnswersTo(w)) { named = true; break; }
                // Said aloud, it is for no bot (10.10, the admin's wish: in the general chat the bots do not take up each
                // other's lines; to a bot one speaks privately): they only hear it. But a line near that calls a bot by
                // its name is a talk with it (11.10: neighbours talk at the fire aloud, the players near hear them): that
                // bot takes it up as said to it (its brain answers, aloud as well).
                b.HearBot(from, text, named, false, line, named ? "name" : null);
                heard.Add(b.Def.Name);
            }
            return heard;
        }

        // ---- the manager's own events ----

        static double Now() => DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;

        void Emit(JObject e)
        {
            e["seq"] = ++eventSeq;
            e["t"] = Math.Round(Now(), 2);
            try
            {
                var fi = new FileInfo(eventsPath);
                if (fi.Exists && fi.Length > 1024 * 1024) File.Move(eventsPath, eventsPath + ".old", true);
                File.AppendAllText(eventsPath, e.ToString(Formatting.None) + "\n");
            }
            catch (Exception ex)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write a manager event: " + ex.Message);
            }
        }
    }
}
