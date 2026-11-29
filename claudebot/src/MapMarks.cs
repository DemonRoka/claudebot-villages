using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Marks on a player's world map from a resident, as a trader's map puts a place on it (22.10: «научить НПС
    /// обмениваться данными с игроком и делать ему отметки на карте… как торговцы дают карты с отметками»).
    /// Order `mark act=put|read|mine|remove to=<player>`.
    ///
    /// The game's own way (read from its code, 1.22): a player's map marks are the waypoints of WaypointMapLayer, a list on
    /// the server kept in the savegame ("playerMapMarkers_v2"), each with its owner's uid; the locator map a trader sells
    /// adds one with AddWaypoint (the list, then the player's marks sent again to their client) and says «Location of …
    /// added to your world map», or «Location already marked» when one stands there. A map item with a place of our own
    /// the game cannot make (its locator map points only at the world's structures), so a resident marks the place on the
    /// player's map itself, as the trader's map does, and says so in the chat.
    ///
    /// Ours are real marks: the player keeps them, edits or deletes them on the map like their own. Their guid tells who
    /// put them (Tag + bot id + "-"), so a resident takes back only its own. A player away is marked when they come in
    /// (kept in the savegame till then). A resident reads a player's marks only when they asked it to; a player who says
    /// /npcmarks off keeps their map closed to the residents.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>An order answered at once (Jobs.cs): it replaces no work.</summary>
        string MarkOrder(JObject o)
        {
            string res;
            var mm = sapi.ModLoader.GetModSystem<MapMarks>();
            if (mm == null || !mm.Ready) throw new TaskFail("no world map on this server (allowMap off?)");
            string act = ((string)o["act"] ?? (o["x"] != null || o["pos"] != null || o["here"] != null ? "put" : "mine")).ToLowerInvariant();
            string to = (string)o["to"] ?? (string)o["player"] ?? (string)o["for"];
            if (string.IsNullOrWhiteSpace(to)) throw new TaskFail("whose map? to=<player name>");
            string uid, name;
            IServerPlayer online;
            if (!mm.Find(to, out uid, out name, out online)) throw new TaskFail("no player called " + to + " has ever been on this server");
            switch (act)
            {
                case "put":
                case "add":
                case "поставить":
                case "отметить":
                {
                    Vec3d at;
                    if (o["here"] != null && (bool)o["here"])
                    {
                        if (bot == null || !bot.Alive) throw new TaskFail("I am not in the world: no «here»");
                        at = bot.ServerPos.XYZ.Clone();
                    }
                    else if (o["pos"] is JArray a && a.Count >= 3) at = new Vec3d((double)a[0], (double)a[1], (double)a[2]);
                    else if (o["x"] != null && o["z"] != null) at = new Vec3d((double)o["x"], o["y"] != null ? (double)o["y"] : sapi.World.BlockAccessor.GetRainMapHeightAt((int)(double)o["x"], (int)(double)o["z"]) + 1, (double)o["z"]);
                    else throw new TaskFail("where? x= y= z= (or pos=[x,y,z], or here=true)");
                    string title = ((string)o["title"] ?? (string)o["text"] ?? "").Trim();
                    if (title.Length == 0) throw new TaskFail("what is there? title='…' (the mark's caption on the map)");
                    if (title.Length > 80) title = title.Substring(0, 80);
                    string icon = MapMarks.IconOf((string)o["icon"]);
                    int color = MapMarks.ColorOf((string)o["color"], icon);
                    bool pinned = o["pinned"] == null || (bool)o["pinned"];
                    string said = mm.Put(def.Id, botName, uid, name, online, at, title, icon, color, pinned);
                    res = said;
                    var e = Ev("mapmark");
                    e["by"] = botName;
                    e["act"] = "put";
                    e["to"] = name;
                    e["title"] = title;
                    e["icon"] = icon;
                    e["pos"] = new JArray((int)Math.Floor(at.X), (int)Math.Floor(at.Y), (int)Math.Floor(at.Z));
                    e["result"] = said;
                    Emit(e);
                    return res;
                }
                case "read":
                case "list":
                case "посмотреть":
                {
                    if (mm.Closed(uid)) throw new TaskFail(name + " keeps their map closed to residents (/npcmarks off)");
                    string q = ((string)o["q"] ?? (string)o["what"] ?? "").Trim().ToLowerInvariant();
                    var rows = new JArray();
                    var lines = new StringBuilder();
                    foreach (Waypoint w in mm.Of(uid))
                    {
                        string t = w.Title ?? w.Text ?? "";
                        if (q.Length > 0 && t.ToLowerInvariant().IndexOf(q, StringComparison.Ordinal) < 0 && (w.Icon ?? "") != q) continue;
                        string by = mm.ByOf(w);
                        rows.Add(new JObject
                        {
                            ["title"] = t, ["icon"] = w.Icon, ["pinned"] = w.Pinned, ["by"] = by,
                            ["pos"] = new JArray((int)Math.Floor(w.Position.X), (int)Math.Floor(w.Position.Y), (int)Math.Floor(w.Position.Z))
                        });
                        if (rows.Count <= 40)
                            lines.Append("«").Append(t).Append("» ").Append(w.Icon).Append(" at ").Append(P(w.Position.AsBlockPos))
                                 .Append(" (map ").Append(MapMarks.MapXZ(w.Position)).Append(")").Append(by != null ? " — set by " + by : "").Append('\n');
                    }
                    var e = Ev("mapmark");
                    e["by"] = botName;
                    e["act"] = "read";
                    e["to"] = name;
                    e["q"] = q;
                    e["rows"] = rows;
                    Emit(e);
                    online?.SendMessage(GlobalConstants.GeneralChatGroup, botName + " смотрит ваши метки на карте" + (q.Length > 0 ? " («" + q + "»)" : "")
                        + ": " + rows.Count + ". Закрыть карту от жителей: /npcmarks off", EnumChatType.Notification);
                    res = rows.Count == 0 ? name + " has no marks on their map" + (q.Length > 0 ? " matching «" + q + "»" : "")
                        : rows.Count + " mark(s) on " + name + "'s map" + (q.Length > 0 ? " matching «" + q + "»" : "") + ":\n" + lines.ToString().TrimEnd()
                          + (rows.Count > 40 ? "\n… and " + (rows.Count - 40) + " more (q= narrows)" : "");
                    return res;
                }
                case "mine":
                case "мои":
                {
                    var lines = new StringBuilder();
                    int n = 0;
                    foreach (Waypoint w in mm.Of(uid))
                        if (MapMarks.IdOf(w) == def.Id)
                        {
                            n++;
                            lines.Append("«").Append(w.Title).Append("» ").Append(w.Icon).Append(" at ").Append(P(w.Position.AsBlockPos)).Append('\n');
                        }
                    foreach (JObject p in mm.Waiting(uid, def.Id))
                    {
                        n++;
                        lines.Append("«").Append((string)p["title"]).Append("» ").Append((string)p["icon"]).Append(" at ")
                             .Append((int)p["x"]).Append(' ').Append((int)p["y"]).Append(' ').Append((int)p["z"]).Append(" — waits till ").Append(name).Append(" comes in\n");
                    }
                    res = n == 0 ? "none of my marks on " + name + "'s map" : n + " of my mark(s) on " + name + "'s map:\n" + lines.ToString().TrimEnd();
                    return res;
                }
                case "arrive":
                {
                    // Testing only (claudebot-debug.txt): the made-up player comes in — the marks waiting for them go on.
                    if (!MapMarks.Debug) throw new TaskFail("debug orders are off on this server");
                    res = mm.Arrived(uid, name, online) + " waiting mark(s) put on " + name + "'s map";
                    return res;
                }
                case "remove":
                case "del":
                case "убрать":
                {
                    string q = ((string)o["title"] ?? (string)o["q"] ?? "").Trim();
                    bool all = o["all"] != null && (bool)o["all"];
                    Vec3d near = o["x"] != null && o["z"] != null ? new Vec3d((double)o["x"], 0, (double)o["z"]) : null;
                    if (q.Length == 0 && !all && near == null) throw new TaskFail("which? title='…' (part of it), x= z=, or all=true (only my own marks are taken off)");
                    int n = mm.Remove(def.Id, uid, online, q, near, all);
                    res = n == 0 ? "no mark of mine on " + name + "'s map like that" : n + " mark(s) of mine taken off " + name + "'s map";
                    if (n > 0) online?.SendMessage(GlobalConstants.GeneralChatGroup, botName + " убрал(а) свои метки с вашей карты: " + n, EnumChatType.Notification);
                    var e = Ev("mapmark");
                    e["by"] = botName;
                    e["act"] = "remove";
                    e["to"] = name;
                    e["n"] = n;
                    Emit(e);
                    return res;
                }
            }
            throw new TaskFail("mark act=put to=<player> x= y= z= title='…' [icon=pick] [color=silver] | act=read to=<player> [q=word] | act=mine to=<player> | act=remove to=<player> title=|x= z=|all=true");
        }
    }

    /// <summary>The players' map marks the residents set and read: the game's waypoint layer, marks waiting for a player away.</summary>
    public class MapMarks : ModSystem
    {
        internal const string Tag = "claudebot-wp-";       // guid prefix: Tag + bot id + "-" + a guid
        const string Key = "claudebot-mapmarks";            // savegame: {"pending": [...], "closed": [uids]}

        static readonly FieldInfo LayersField = typeof(WorldMapManager).GetField("MapLayers");
        static readonly FieldInfo PointsField = typeof(WaypointMapLayer).GetField("Waypoints");
        static readonly MethodInfo ResendTo = typeof(WaypointMapLayer).GetMethod("ResendWaypoints", BindingFlags.NonPublic | BindingFlags.Instance);

        ICoreServerAPI sapi;
        WaypointMapLayer layer;
        JArray pending = new JArray();       // {uid, name, bot, by, title, icon, color, pinned, x, y, z, t}
        JArray closed = new JArray();        // uids of players whose map the residents do not read

        internal bool Ready => layer != null;

        internal static bool Debug => System.IO.File.Exists(System.IO.Path.Combine(GamePaths.DataPath, "claudebot-debug.txt"));

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            api.Event.SaveGameLoaded += Load;
            api.Event.GameWorldSave += Save;
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, Begin);
            api.Event.PlayerNowPlaying += Arrived;
            api.ChatCommands.Create("npcmarks")
                .WithDescription("Whether the residents may read the marks on your map when you ask them: /npcmarks off|on")
                .RequiresPrivilege(Privilege.chat)
                .RequiresPlayer()
                .WithArgs(api.ChatCommands.Parsers.OptionalWord("onoff"))
                .HandleWith(OnCommand);
        }

        void Begin()
        {
            var maps = sapi.ModLoader.GetModSystem<WorldMapManager>();
            var layers = maps == null || LayersField == null ? null : LayersField.GetValue(maps) as System.Collections.IList;
            if (layers != null) foreach (object l in layers) if (l is WaypointMapLayer w) layer = w;
            if (layer == null || PointsField == null || ResendTo == null)
            {
                sapi.Logger.Warning("[ClaudeBot] no waypoint map layer here: residents cannot mark players' maps");
                layer = null;
            }
        }

        void Load()
        {
            try
            {
                byte[] data = sapi.WorldManager.SaveGame.GetData(Key);
                if (data == null) return;
                var j = JObject.Parse(Encoding.UTF8.GetString(data));
                pending = j["pending"] as JArray ?? new JArray();
                closed = j["closed"] as JArray ?? new JArray();
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot read the residents' waiting map marks: " + e.Message);
            }
        }

        void Save()
        {
            var j = new JObject { ["pending"] = pending, ["closed"] = closed };
            sapi.WorldManager.SaveGame.StoreData(Key, Encoding.UTF8.GetBytes(j.ToString(Newtonsoft.Json.Formatting.None)));
        }

        List<Waypoint> Points() => layer == null ? null : PointsField.GetValue(layer) as List<Waypoint>;

        void Resend(IServerPlayer p)
        {
            if (p != null && p.ConnectionState == EnumClientState.Playing) ResendTo.Invoke(layer, new object[] { p });
        }

        // ---- players ----

        /// <summary>A player by name (online first, then anyone who has been here): their uid and name as the game has it.</summary>
        internal bool Find(string who, out string uid, out string name, out IServerPlayer online)
        {
            uid = name = null;
            online = null;
            who = (who ?? "").Trim();
            foreach (IPlayer ip in sapi.World.AllOnlinePlayers)
                if (string.Equals(ip.PlayerName, who, StringComparison.OrdinalIgnoreCase) && ip is IServerPlayer sp)
                {
                    uid = sp.PlayerUID;
                    name = sp.PlayerName;
                    online = sp.ConnectionState == EnumClientState.Playing ? sp : null;
                    return true;
                }
            IServerPlayerData d = sapi.PlayerData.GetPlayerDataByLastKnownName(who);
            if (d == null && Debug && who.Length > 0)
            {
                // A test server (claudebot-debug.txt) has no players: a made-up one by that name, never in the game.
                uid = "claudebot-test-" + who.ToLowerInvariant();
                name = who;
                return true;
            }
            if (d == null) return false;
            uid = d.PlayerUID;
            name = d.LastKnownPlayername ?? who;
            return true;
        }

        internal bool Closed(string uid)
        {
            foreach (JToken t in closed) if ((string)t == uid) return true;
            return false;
        }

        TextCommandResult OnCommand(TextCommandCallingArgs args)
        {
            string uid = args.Caller.Player.PlayerUID;
            string w = ((args[0] as string) ?? "").ToLowerInvariant();
            bool isClosed = Closed(uid);
            bool close = w == "off" ? true : w == "on" ? false : !isClosed;
            for (int i = closed.Count - 1; i >= 0; i--) if ((string)closed[i] == uid) closed.RemoveAt(i);
            if (close) closed.Add(uid);
            return TextCommandResult.Success(close
                ? "Жители больше не смотрят ваши метки на карте (вернуть: /npcmarks on). Свои метки они ставить могут, а вы — удалять."
                : "Жители смотрят ваши метки на карте, когда вы их об этом просите (закрыть: /npcmarks off).");
        }

        // ---- marks ----

        internal IEnumerable<Waypoint> Of(string uid)
        {
            List<Waypoint> list = Points();
            if (list == null) yield break;
            foreach (Waypoint w in list.ToArray()) if (w != null && w.OwningPlayerUid == uid && w.Position != null) yield return w;
        }

        /// <summary>The bot that put it (from the guid), or 0 for the player's own.</summary>
        internal static int IdOf(Waypoint w)
        {
            if (w.Guid == null || !w.Guid.StartsWith(Tag)) return 0;
            string rest = w.Guid.Substring(Tag.Length);
            int dash = rest.IndexOf('-');
            int id;
            return dash > 0 && int.TryParse(rest.Substring(0, dash), out id) ? id : 0;
        }

        internal string ByOf(Waypoint w)
        {
            int id = IdOf(w);
            if (id == 0) return null;
            var mgr = sapi.ModLoader.GetModSystem<BotManager>();
            if (mgr != null) foreach (ClaudeBotSystem b in mgr.Bots) if (b.Def.Id == id) return b.Def.Name;
            return "resident #" + id;
        }

        static bool Same(Waypoint w, Vec3d at, string title, string icon)
            => Math.Abs(w.Position.X - at.X) <= 3 && Math.Abs(w.Position.Z - at.Z) <= 3
               && (string.Equals((w.Title ?? "").Trim(), title, StringComparison.OrdinalIgnoreCase) || (w.Icon ?? "") == icon);

        /// <summary>A mark on a player's map now (online) or when they come in; never twice in one place.</summary>
        internal string Put(int bot, string by, string uid, string name, IServerPlayer online, Vec3d at, string title, string icon, int color, bool pinned)
        {
            foreach (Waypoint w in Of(uid))
                if (Same(w, at, title, icon)) return "already on " + name + "'s map: «" + w.Title + "» at " + Pos(w.Position) + " — not put twice";
            foreach (JObject p in pending)
                if ((string)p["uid"] == uid && Math.Abs((double)p["x"] - at.X) <= 3 && Math.Abs((double)p["z"] - at.Z) <= 3
                    && (string.Equals((string)p["title"], title, StringComparison.OrdinalIgnoreCase) || (string)p["icon"] == icon))
                    return "already waiting for " + name + " to come in: «" + (string)p["title"] + "» — not put twice";
            if (online == null)
            {
                pending.Add(new JObject
                {
                    ["uid"] = uid, ["name"] = name, ["bot"] = bot, ["by"] = by, ["title"] = title, ["icon"] = icon, ["color"] = color,
                    ["pinned"] = pinned, ["x"] = at.X, ["y"] = at.Y, ["z"] = at.Z, ["t"] = sapi.World.ElapsedMilliseconds
                });
                Save();
                return name + " is not in the game: «" + title + "» at " + Pos(at) + " goes on their map when they come in";
            }
            Add(bot, uid, online, at, title, icon, color, pinned);
            online.SendMessage(GlobalConstants.GeneralChatGroup, by + " отметил(а) у вас на карте: «" + title + "» (" + MapXZ(at) + ")", EnumChatType.Notification);
            return "put on " + name + "'s map: «" + title + "» (" + icon + ") at " + Pos(at) + ", map " + MapXZ(at);
        }

        void Add(int bot, string uid, IServerPlayer p, Vec3d at, string title, string icon, int color, bool pinned)
        {
            Points().Add(new Waypoint
            {
                Guid = Tag + bot + "-" + Guid.NewGuid().ToString("N"),
                OwningPlayerUid = uid,
                Position = at.Clone(),
                Title = title,
                Icon = icon,
                Color = color,
                Pinned = pinned
            });
            Resend(p);
        }

        void Arrived(IServerPlayer p)
        {
            Arrived(p.PlayerUID, p.PlayerName, p);
        }

        /// <summary>The marks waiting for a player put on their map (p: null for a test player, who has no client).</summary>
        internal int Arrived(string uid, string name, IServerPlayer p)
        {
            if (layer == null || pending.Count == 0) return 0;
            var told = new StringBuilder();
            int n = 0;
            for (int i = 0; i < pending.Count; i++)
            {
                var j = pending[i] as JObject;
                if (j == null || (string)j["uid"] != uid) continue;
                pending.RemoveAt(i--);
                var at = new Vec3d((double)j["x"], (double)j["y"], (double)j["z"]);
                string title = (string)j["title"], icon = (string)j["icon"];
                bool dup = false;
                foreach (Waypoint w in Of(uid)) if (Same(w, at, title, icon)) dup = true;
                if (dup) continue;
                Points().Add(new Waypoint
                {
                    Guid = Tag + (int)j["bot"] + "-" + Guid.NewGuid().ToString("N"),
                    OwningPlayerUid = uid, Position = at, Title = title, Icon = icon,
                    Color = (int)j["color"], Pinned = (bool?)j["pinned"] ?? true
                });
                n++;
                told.Append(n > 1 ? "; " : "").Append((string)j["by"]).Append(": «").Append(title).Append("» (").Append(MapXZ(at)).Append(")");
            }
            if (n == 0) return 0;
            Save();
            Resend(p);
            p?.SendMessage(GlobalConstants.GeneralChatGroup, "Пока вас не было, жители отметили у вас на карте: " + told, EnumChatType.Notification);
            sapi.Logger.Notification("[ClaudeBot] map marks: " + n + " waiting mark(s) put on " + name + "'s map: " + told);
            return n;
        }

        internal IEnumerable<JObject> Waiting(string uid, int bot)
        {
            foreach (JToken t in pending)
                if (t is JObject j && (string)j["uid"] == uid && (int)j["bot"] == bot) yield return j;
        }

        internal int Remove(int bot, string uid, IServerPlayer online, string q, Vec3d near, bool all)
        {
            System.Func<string, double, double, bool> match = (title, x, z) =>
                all || (q.Length > 0 ? (title ?? "").IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0 : true)
                       && (near == null || Math.Abs(x - near.X) <= 3 && Math.Abs(z - near.Z) <= 3);
            int n = 0;
            List<Waypoint> list = Points();
            for (int i = list.Count - 1; i >= 0; i--)
            {
                Waypoint w = list[i];
                if (w == null || w.OwningPlayerUid != uid || IdOf(w) != bot || w.Position == null) continue;
                if (!match(w.Title, w.Position.X, w.Position.Z)) continue;
                list.RemoveAt(i);
                n++;
            }
            for (int i = pending.Count - 1; i >= 0; i--)
            {
                var j = pending[i] as JObject;
                if (j == null || (string)j["uid"] != uid || (int)j["bot"] != bot) continue;
                if (!match((string)j["title"], (double)j["x"], (double)j["z"])) continue;
                pending.RemoveAt(i);
                n++;
            }
            if (n > 0)
            {
                Save();
                Resend(online);
            }
            return n;
        }

        // ---- words ----

        static string Pos(Vec3d v) => (int)Math.Floor(v.X) + " " + (int)Math.Floor(v.Y) + " " + (int)Math.Floor(v.Z);

        /// <summary>Where the game's map shows it (the world's middle is 0,0).</summary>
        internal static string MapXZ(Vec3d v) => ((int)Math.Floor(v.X) - 512000) + ", " + ((int)Math.Floor(v.Z) - 512000);

        // The game's waypoint icons (assets/survival/textures/icons/worldmap), with Russian words for them.
        static readonly string[] Icons = { "circle", "turnip", "grain", "apple", "berries", "mushroom", "bee", "cave", "gear", "gravestone",
            "home", "ladder", "pick", "propick", "rocks", "ruins", "skull_and_crossbones", "spiral", "star1", "star2", "trader", "tree",
            "tree2", "vessel", "x" };
        static readonly string[][] IconWords =
        {
            new[] { "pick", "кирк", "руд", "жил", "шахт", "ore", "mine" }, new[] { "propick", "щуп", "развед" },
            new[] { "rocks", "камн", "камен", "карьер", "глин" }, new[] { "cave", "пещер", "нор" }, new[] { "home", "дом", "изб", "база" },
            new[] { "trader", "торгов", "купец" }, new[] { "ruins", "руин", "развал" }, new[] { "spiral", "транслок", "портал" },
            new[] { "berries", "ягод", "куст" }, new[] { "mushroom", "гриб" }, new[] { "apple", "яблок", "сад", "плод" },
            new[] { "grain", "зерн", "пшен", "поле" }, new[] { "turnip", "реп", "огород", "овощ" }, new[] { "bee", "пчел", "пчёл", "ул" },
            new[] { "tree", "дерев", "лес" }, new[] { "vessel", "склад", "сосуд", "кладов", "сундук" }, new[] { "gear", "шестер", "мельн", "механ" },
            new[] { "ladder", "лестн" }, new[] { "gravestone", "могил" }, new[] { "skull_and_crossbones", "череп", "опасн" },
            new[] { "star1", "звезд", "звёзд" }, new[] { "x", "крест" }, new[] { "circle", "круг", "точк" },
        };

        internal static string IconOf(string w)
        {
            w = (w ?? "").Trim().ToLowerInvariant();
            if (w.Length == 0) return "circle";
            if (Array.IndexOf(Icons, w) >= 0) return w;
            foreach (string[] g in IconWords)
                for (int i = 1; i < g.Length; i++) if (w.StartsWith(g[i])) return g[0];
            throw new TaskFail("no such map icon: " + w + " (" + string.Join(", ", Icons) + ")");
        }

        static readonly string[][] ColorWords =
        {
            new[] { "#c8ccd4", "silver", "серебр" }, new[] { "#e8c040", "gold", "золот" }, new[] { "#c87533", "copper", "мед", "мёд" },
            new[] { "#e03030", "red", "красн" }, new[] { "#40b040", "green", "зелен", "зелён" }, new[] { "#3070e0", "blue", "син" },
            new[] { "#60c0f0", "cyan", "голуб" }, new[] { "#f0e040", "yellow", "желт", "жёлт" }, new[] { "#ffffff", "white", "бел" },
            new[] { "#202020", "black", "черн", "чёрн" }, new[] { "#f08020", "orange", "оранж" }, new[] { "#a050d0", "purple", "фиолет", "пурпур" },
            new[] { "#8b5a2b", "brown", "коричн", "бур" }, new[] { "#909090", "gray", "grey", "сер" }, new[] { "#5a6070", "iron", "желез" },
            new[] { "#606868", "tin", "олов" }, new[] { "#405060", "lead", "свин" },
        };

        /// <summary>A colour by name (English, a Russian stem) or #rrggbb; none given — one for the icon.</summary>
        internal static int ColorOf(string w, string icon)
        {
            w = (w ?? "").Trim().ToLowerInvariant();
            string hex = null;
            if (w.Length == 7 && w[0] == '#') hex = w;
            else if (w.Length > 0)
            {
                foreach (string[] g in ColorWords)
                    for (int i = 1; i < g.Length && hex == null; i++) if (g[i] == w || i > 1 && w.StartsWith(g[i]) || w == g[1]) hex = g[0];
                if (hex == null) throw new TaskFail("no such colour: " + w + " (silver, gold, copper, red, green, blue, yellow, white, black, orange, purple, brown, gray, or #rrggbb)");
            }
            else hex = icon == "pick" || icon == "propick" || icon == "rocks" ? "#c8ccd4" : icon == "home" ? "#e8c040" : icon == "trader" ? "#40b040"
                : icon == "spiral" ? "#a050d0" : icon == "cave" ? "#8b5a2b" : "#ffffff";
            try
            {
                return ColorUtil.Hex2Int(hex) | unchecked((int)0xFF000000);
            }
            catch (FormatException)
            {
                throw new TaskFail("no such colour: " + w);
            }
        }
    }
}
