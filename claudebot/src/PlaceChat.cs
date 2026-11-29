using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Server;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// A place with a chat of its own (12.10, the player's wish: every village and the player's base has its chat, for the
    /// news of the place): a village of claudebots/village.json (Key: its number) or the player's base (Key "base"). The
    /// admin panel lists the places and who lives in each in claudebots/chats.json; the mod keeps a player group per place
    /// (a tab of its name in every player's chat) and writes claudebots/chats-state.json: the groups' ids, who is in them.
    /// Players, the admin from the panel and the bots who live there write in it; a line there reaches only the bots of
    /// that place, so the villages do not hear each other.
    /// </summary>
    internal class Place
    {
        public string Key;                  // the village's number, or "base"
        public string Name;                 // the place's name (chats.json)
        public int[] Bots = new int[0];     // the bots who live there (chats.json)
        public int Group;                   // its player group; 0: none yet
        public string GroupName;            // the group's name in the game: Name, or "Name · чат" when another group had that name
        public bool Active;                 // in chats.json now; a place gone from it keeps its group, but its lines reach no bot
        public string Error;                // the last trouble with its group (said in the log once)
    }

    static partial class ChatTabs
    {
        /// <summary>Every player group of the server (the engine's dictionary, through reflection).</summary>
        internal static List<PlayerGroup> AllGroups()
        {
            var res = new List<PlayerGroup>();
            var d = groupsById == null ? null : groupsById.GetValue(sapi.Groups) as IDictionary;
            if (d == null) return res;
            foreach (object v in d.Values)
            {
                var g = v as PlayerGroup;
                if (g != null) res.Add(g);
            }
            return res;
        }

        /// <summary>Whether a group other than self has this name (compared as the game does: in any case).</summary>
        internal static bool NameTaken(string name, PlayerGroup self)
        {
            foreach (PlayerGroup g in AllGroups())
            {
                if (g != self && g.Name != null && string.Equals(g.Name, name, StringComparison.CurrentCultureIgnoreCase)) return true;
            }
            return false;
        }

        /// <summary>A new group of this name (the caller found it free), with the mark that tells it is ours (kept in playergroups.json).</summary>
        internal static PlayerGroup Make(string name, string mark)
        {
            var g = new PlayerGroup { Name = name, OwnerUID = "", JoinPolicy = "inviteonly", CreatedDate = DateTime.Now.ToLongDateString(), Md5Identifier = mark };
            sapi.Groups.AddPlayerGroup(g);
            MarkGroups();
            return g;
        }

        /// <summary>The group gets exactly this name: the players online in it see it at once, the others when they come.</summary>
        internal static void SetName(PlayerGroup g, string name)
        {
            g.Name = name;
            MarkGroups();
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
            {
                var p = pl as IServerPlayer;
                IDictionary d = MembershipsOf(p);
                if (d == null || !d.Contains(g.Uid)) continue;
                var m = d[g.Uid] as PlayerGroupMembership;
                if (m != null) m.GroupName = name;
                MarkData();
                sendGroup.Invoke(groupsSystem, new object[] { p, g, d[g.Uid] });
            }
        }

        /// <summary>A player in the game now: past joining (their client has loaded), not gone.</summary>
        internal static bool Playing(IServerPlayer p) =>
            p != null && (p.ConnectionState == EnumClientState.Connected || p.ConnectionState == EnumClientState.Playing);

        /// <summary>The names of the players in the game who are members of the group.</summary>
        internal static List<string> OnlineMembers(int uid)
        {
            var res = new List<string>();
            if (uid <= 0) return res;
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
            {
                var p = pl as IServerPlayer;
                if (Playing(p) && IsMember(p, uid)) res.Add(p.PlayerName);
            }
            return res;
        }
    }

    public partial class BotManager
    {
        // ---- the chats of places ----

        const string PlacesKey = "claudebot-chats";         // the savegame's note of the places' groups
        const string PlaceMark = "claudebot-place-";        // + the key: a place's group says so in its Md5Identifier (playergroups.json)
        const string ChatSuffix = " · чат";                 // after the place's name when another group has that name

        readonly List<Place> places = new List<Place>();    // the places of chats.json in its order, then those gone from it
        string chatsPath, chatsStatePath;
        DateTime chatsSeen;                                 // chats.json's time when it was read last (MinValue: there was none)
        DateTime chatsBad = DateTime.MinValue;              // a time of it that could not be read (said once)
        string chatsStateLast;                              // what chats-state.json says (but its time): rewritten when that changes
        string placesLogged;                                // the places as the log said them last
        bool placesUp;
        DateTime placeAreasSeen;
        readonly Dictionary<string, double[]> placeAreas = new Dictionary<string, double[]>();

        // Geography is independent of residency. A visitor keeps their home and joins the local conversation.
        void ReadPlaceAreas()
        {
            string path = Path.Combine(dir, "village.json");
            DateTime stamp = File.Exists(path) ? File.GetLastWriteTimeUtc(path) : DateTime.MinValue;
            if (stamp == placeAreasSeen) return;
            var next = new Dictionary<string, double[]>();
            var homes = new Dictionary<string, string>();
            if (stamp != DateTime.MinValue)
            {
                JObject board = JObject.Parse(File.ReadAllText(path));
                foreach (JObject v in board["villages"] as JArray ?? new JArray())
                    if (v["center"] is JArray c && c.Count >= 2)
                        next[Str(v["id"])] = new[] { (double)c[0], (double)c[c.Count - 1], 48.0 };
                if (board["baseSpot"] is JArray b && b.Count >= 3)
                    next["base"] = new[] { (double)b[0], (double)b[2], (double?)board["baseArea"]?["r"] ?? 64.0 };
                // Players who are members of a village (keys "p:Name", village.py): «жители, …» from them reaches their
                // own village's residents wherever they are (10.11: a player is a village's elder).
                if (board["members"] is JObject members)
                    foreach (var kv in members)
                    {
                        if (!kv.Key.StartsWith("p:")) continue;
                        string vid = Str((kv.Value as JObject)?["village"]);
                        if (!string.IsNullOrEmpty(vid)) homes[Low(kv.Key.Substring(2))] = vid;
                    }
            }
            placeAreas.Clear();
            foreach (var area in next) placeAreas[area.Key] = area.Value;
            playerHomes.Clear();
            foreach (var h in homes) playerHomes[h.Key] = h.Value;
            placeAreasSeen = stamp;
        }

        // A player's village (its number as text), by the player's name in lower case: the members "p:Name" of village.json.
        readonly Dictionary<string, string> playerHomes = new Dictionary<string, string>();

        /// <summary>Whether bot b lives in the village the player is a member of.</summary>
        internal bool LivesWithPlayer(ClaudeBotSystem b, string player)
        {
            string vid;
            if (string.IsNullOrEmpty(player) || !playerHomes.TryGetValue(Low(player), out vid)) return false;
            Place home = PlaceOfBot(b.Def.Id);
            return home != null && home.Key == vid;
        }

        internal Place PlaceAtBot(ClaudeBotSystem b)
        {
            Vec3d pos = b.PlacePosition;
            if (pos == null) return null;
            Place best = null;
            double distance = double.MaxValue;
            foreach (Place pl in places)
            {
                double[] area;
                if (!pl.Active || !placeAreas.TryGetValue(pl.Key, out area)) continue;
                double dx = pos.X - area[0], dz = pos.Z - area[1], d = dx * dx + dz * dz;
                if (d <= area[2] * area[2] && d < distance) { best = pl; distance = d; }
            }
            return best;
        }

        internal Place SpeechPlace(ClaudeBotSystem b, string key)
        {
            Place here = PlaceAtBot(b), home = PlaceOfBot(b.Def.Id);
            if (string.IsNullOrEmpty(key)) return here ?? home;
            if (here != null && here.Key == key) return here;
            if (home != null && home.Key == key) return home;
            throw new TaskFail("I am not at that place and do not live there: " + key);
        }

        static string Br(string s) => (s ?? "").Replace("{", "{{").Replace("}", "}}");

        /// <summary>A JSON value as text (a number too: key 1 is "1"); null for anything else.</summary>
        static string Str(JToken t)
        {
            var v = t as JValue;
            return v == null || v.Value == null ? null : Convert.ToString(v.Value, CultureInfo.InvariantCulture);
        }

        /// <summary>
        /// At RunGame, once the bots' tabs are there: the places' groups noted in the savegame, chats.json read and a group
        /// made for each new place; from then on chats.json is looked at every 5 s, and every player who comes into the game
        /// becomes a member of each place's group (a tab of its name appears in their chat; their chat is not turned to it).
        /// </summary>
        void PlacesInit()
        {
            try
            {
                chatsPath = Path.Combine(dir, "chats.json");
                chatsStatePath = Path.Combine(dir, "chats-state.json");
                LoadPlaces();
                placesUp = true;
                sapi.Event.PlayerNowPlaying += p => sapi.Event.RegisterCallback(dt => PlacesPlayerCame(p), 1500);
                sapi.Event.RegisterGameTickListener(TickWatch.Watched("place chats", dt => PlacesTick(false)), 5000);
                PlacesTick(true);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] place chats are off: " + Br(e.ToString()));
            }
        }

        /// <summary>The places' groups as the savegame noted them: a place keeps its group (and its tab) across restarts.</summary>
        void LoadPlaces()
        {
            byte[] data = sapi.WorldManager.SaveGame.GetData(PlacesKey);
            if (data == null) return;
            try
            {
                var ps = JObject.Parse(Encoding.UTF8.GetString(data))["places"] as JObject;
                if (ps == null) return;
                foreach (JProperty p in ps.Properties())
                {
                    var o = p.Value as JObject;
                    if (o == null || places.Exists(x => x.Key == p.Name)) continue;
                    places.Add(new Place { Key = p.Name, Name = Str(o["name"]) ?? p.Name, Group = (int?)o["group"] ?? 0, GroupName = Str(o["groupName"]) });
                }
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] place chats: cannot read the savegame's note: " + Br(e.Message));
            }
        }

        void SavePlaces()
        {
            var ps = new JObject();
            foreach (Place pl in places)
            {
                var o = new JObject { ["group"] = pl.Group, ["name"] = pl.Name };
                if (pl.GroupName != null) o["groupName"] = pl.GroupName;
                ps[pl.Key] = o;
            }
            sapi.WorldManager.SaveGame.StoreData(PlacesKey, Encoding.UTF8.GetBytes(new JObject { ["places"] = ps }.ToString(Formatting.None)));
        }

        /// <summary>Every 5 s: chats.json read again when it changed; a place's group that went missing made again; chats-state.json kept.</summary>
        void PlacesTick(bool first)
        {
            if (!placesUp) return;
            try
            {
                ReadPlaceAreas();
                DateTime m = File.Exists(chatsPath) ? File.GetLastWriteTimeUtc(chatsPath) : DateTime.MinValue;
                if (first || m != chatsSeen)
                {
                    if (ReadChats(m)) chatsSeen = m;
                }
                else if (ChatTabs.Ready)
                {
                    bool changed = false;
                    foreach (Place pl in places)
                    {
                        if (!pl.Active) continue;
                        PlayerGroup g = ChatTabs.ById(pl.Group);
                        if (g == null || g.Md5Identifier != PlaceMark + pl.Key || g.Name != pl.GroupName) changed |= EnsurePlaceGroup(pl);
                    }
                    if (changed) SavePlaces();
                }
                WriteChatsState();
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] place chats: " + Br(e.ToString()));
            }
        }

        /// <summary>
        /// chats.json (the panel's, rewritten whole): {"t": …, "places": [{"key": "1", "name": "Деревня", "bots": [3,4,5]}, …]}.
        /// Its places become the active ones in its order (a group for a new one, a new name for a renamed one); the places
        /// gone from it keep their groups, but no bot hears their lines. No file: no place is active. False when it could not
        /// be read (it is read again on the next look).
        /// </summary>
        bool ReadChats(DateTime m)
        {
            var seen = new List<Place>();
            if (m != DateTime.MinValue)
            {
                JArray arr;
                try
                {
                    arr = JObject.Parse(File.ReadAllText(chatsPath))["places"] as JArray;
                }
                catch (Exception e)
                {
                    if (chatsBad != m) sapi.Logger.Warning("[ClaudeBot] place chats: cannot read chats.json: " + Br(e.Message));
                    chatsBad = m;
                    return false;
                }
                for (int i = 0; arr != null && i < arr.Count; i++)
                {
                    var p = arr[i] as JObject;
                    if (p == null) continue;
                    string key = (Str(p["key"]) ?? "").Trim();
                    if (key.Length == 0 || seen.Exists(x => x.Key == key)) continue;
                    string name = (Str(p["name"]) ?? "").Trim();
                    if (name.Length == 0) name = key == "base" ? "База игрока" : "Деревня " + key;
                    var ids = new List<int>();
                    var ba = p["bots"] as JArray;
                    for (int k = 0; ba != null && k < ba.Count; k++)
                    {
                        int id;
                        if (int.TryParse((Str(ba[k]) ?? "").Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out id) && !ids.Contains(id)) ids.Add(id);
                    }
                    seen.Add(new Place { Key = key, Name = name, Bots = ids.ToArray() });
                }
            }
            var now = new List<Place>();
            foreach (Place s in seen)
            {
                Place pl = places.Find(x => x.Key == s.Key) ?? new Place { Key = s.Key };
                pl.Name = s.Name;
                pl.Bots = s.Bots;
                pl.Active = true;
                now.Add(pl);
            }
            foreach (Place pl in places)
            {
                if (now.Contains(pl)) continue;
                pl.Active = false;
                now.Add(pl);
            }
            places.Clear();
            places.AddRange(now);
            foreach (Place pl in places) if (pl.Active) EnsurePlaceGroup(pl);
            SavePlaces();
            string said = PlacesText();
            if (said != placesLogged) Log("place chats: " + Br(said));
            placesLogged = said;
            return true;
        }

        /// <summary>The active places in a line for the log: key «group's name» group N, bots.</summary>
        string PlacesText()
        {
            var sb = new StringBuilder();
            foreach (Place pl in places)
            {
                if (!pl.Active) continue;
                sb.Append(sb.Length > 0 ? "; " : "").Append(pl.Key).Append(" «").Append(pl.GroupName ?? pl.Name).Append("» group ").Append(pl.Group).Append(", bots");
                foreach (int id in pl.Bots) sb.Append(' ').Append(id);
            }
            return sb.Length == 0 ? "none" : sb.ToString();
        }

        /// <summary>
        /// The place's group: the one the savegame noted, else the one with its mark (a world brought back from a copy),
        /// else a new one. Its name is the place's, or "Name · чат" when another group has that name; a renamed place renames
        /// it. A group made or found anew gets every player in the game as a member. True when the group or its name changed.
        /// </summary>
        bool EnsurePlaceGroup(Place pl)
        {
            if (!ChatTabs.Ready) return false;
            try
            {
                string mark = PlaceMark + pl.Key;
                PlayerGroup g = ChatTabs.ById(pl.Group);
                if (g != null && g.Md5Identifier != mark) g = null;
                if (g == null) g = ChatTabs.AllGroups().Find(x => x.Md5Identifier == mark);
                bool made = false, renamed = false;
                string was = g == null ? null : g.Name;
                if (g == null)
                {
                    g = ChatTabs.Make(FreeGroupName(pl.Name, null), mark);
                    made = true;
                }
                else if (!NameFits(g, pl.Name))
                {
                    ChatTabs.SetName(g, FreeGroupName(pl.Name, g));
                    renamed = true;
                }
                bool anew = pl.Group != g.Uid;
                bool changed = made || renamed || anew || pl.GroupName != g.Name;
                pl.Group = g.Uid;
                pl.GroupName = g.Name;
                pl.Error = null;
                if (made || anew) JoinPlayers(g);
                if (made) Log("place chat " + Br(pl.Key) + " «" + Br(pl.Name) + "»: group " + g.Uid + " «" + Br(g.Name) + "» made");
                else if (renamed) Log("place chat " + Br(pl.Key) + ": group " + g.Uid + " renamed «" + Br(was) + "» -> «" + Br(g.Name) + "»");
                return changed;
            }
            catch (Exception e)
            {
                if (pl.Error != e.Message) sapi.Logger.Warning("[ClaudeBot] place chat " + Br(pl.Key) + ": " + Br(e.ToString()));
                pl.Error = e.Message;
                return false;
            }
        }

        /// <summary>The name for a place's group: the place's own, else "Name · чат" (then "Name · чат 2"…) when another group has it.</summary>
        static string FreeGroupName(string name, PlayerGroup self)
        {
            if (!ChatTabs.NameTaken(name, self)) return name;
            string n = name + ChatSuffix;
            for (int i = 2; i < 100 && ChatTabs.NameTaken(n, self); i++) n = name + ChatSuffix + " " + i;
            return n;
        }

        /// <summary>Whether the group's name does for the place: its name or "Name · чат" (N), and no other group has it.</summary>
        static bool NameFits(PlayerGroup g, string name)
        {
            string n = g.Name ?? "";
            string with = name + ChatSuffix;
            int k;
            bool ours = n == name || n == with || (n.StartsWith(with + " ", StringComparison.Ordinal) && int.TryParse(n.Substring(with.Length + 1), out k));
            return ours && !ChatTabs.NameTaken(n, g);
        }

        /// <summary>Every player in the game becomes a member of the group: a tab appears in their chat (it is not turned to it).</summary>
        void JoinPlayers(PlayerGroup g)
        {
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
            {
                var p = pl as IServerPlayer;
                if (!ChatTabs.Playing(p) || ChatTabs.IsMember(p, g.Uid)) continue;
                try
                {
                    ChatTabs.Join(p, g);
                }
                catch (Exception e)
                {
                    sapi.Logger.Warning("[ClaudeBot] place chat: " + Br(p.PlayerName) + " not joined to group " + g.Uid + ": " + Br(e.Message));
                }
            }
        }

        /// <summary>A player came into the game: a member of every place's chat (again, if they had left one).</summary>
        void PlacesPlayerCame(IServerPlayer p)
        {
            if (!placesUp || !ChatTabs.Ready || !ChatTabs.Playing(p)) return;
            try
            {
                foreach (Place pl in places)
                {
                    if (!pl.Active) continue;
                    PlayerGroup g = ChatTabs.ById(pl.Group);
                    if (g != null && !ChatTabs.IsMember(p, g.Uid)) ChatTabs.Join(p, g);
                }
                WriteChatsState();
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] place chats: " + Br(p.PlayerName) + " came: " + Br(e.Message));
            }
        }

        /// <summary>
        /// claudebots/chats-state.json, for the panel (rewritten when it changes): {"t": …, "places": {"1": {"group": 15,
        /// "name": "Деревня", "bots": [3,4,5], "players": ["PlayerA"]}, …}}. bots: those of the list who hear the place's
        /// chat; players: the players in the game who are in its group; groupName when it is not the place's name; unknown:
        /// numbers of chats.json with no bot; "old": the places gone from chats.json, with their groups.
        /// </summary>
        void WriteChatsState()
        {
            var ps = new JObject();
            var old = new JObject();
            foreach (Place pl in places)
            {
                var o = new JObject { ["group"] = pl.Group, ["name"] = pl.Name };
                if (pl.GroupName != null && pl.GroupName != pl.Name) o["groupName"] = pl.GroupName;
                if (!pl.Active)
                {
                    old[pl.Key] = o;
                    continue;
                }
                var hear = new JArray();
                var visitors = new JArray();
                foreach (ClaudeBotSystem b in PlaceBots(pl))
                    if (Array.IndexOf(pl.Bots, b.Def.Id) >= 0) hear.Add(b.Def.Id);
                    else visitors.Add(b.Def.Id);
                var unknown = new JArray();
                foreach (int id in pl.Bots) if (!bots.Exists(x => x.Def.Id == id)) unknown.Add(id);
                o["bots"] = hear;
                o["visitors"] = visitors;
                if (unknown.Count > 0) o["unknown"] = unknown;
                o["players"] = new JArray(ChatTabs.OnlineMembers(pl.Group).ToArray());
                ps[pl.Key] = o;
            }
            string body = ps.ToString(Formatting.None) + old.ToString(Formatting.None) + ChatTabs.Ready;
            if (body == chatsStateLast && File.Exists(chatsStatePath)) return;
            var st = new JObject { ["t"] = Math.Round(Now(), 2), ["places"] = ps };
            if (old.Count > 0) st["old"] = old;
            if (!ChatTabs.Ready) st["error"] = "chat tabs are off: the engine's player groups were not found";
            try
            {
                string tmp = chatsStatePath + ".tmp";
                File.WriteAllText(tmp, st.ToString(Formatting.Indented));
                File.Move(tmp, chatsStatePath, true);
                chatsStateLast = body;
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write chats-state.json: " + Br(e.Message));
            }
        }

        /// <summary>The place a bot lives in (the first of chats.json that lists it), or null.</summary>
        internal Place PlaceOfBot(int id)
        {
            foreach (Place pl in places) if (pl.Active && Array.IndexOf(pl.Bots, id) >= 0) return pl;
            return null;
        }

        /// <summary>The bots of the list who live in the place (but one being removed): they hear its chat.</summary>
        internal List<ClaudeBotSystem> PlaceBots(Place pl)
        {
            var res = new List<ClaudeBotSystem>();
            foreach (int id in pl.Bots)
            {
                ClaudeBotSystem b = bots.Find(x => x.Def.Id == id);
                if (b != null && !b.Def.Removing && !res.Contains(b)) res.Add(b);
            }
            foreach (ClaudeBotSystem b in bots)
                if (!b.Def.Removing && !res.Contains(b) && PlaceAtBot(b) == pl) res.Add(b);
            return res;
        }

        /// <summary>
        /// A player's line in a group (OnChat): when the group is a place's, every bot who lives there hears it (a chat event,
        /// why "place") and no other bot does. The line is not taken out of the chat: the game passes it round the group (all
        /// the players in the game) and writes it in the chat log itself. True when it was a place's group (a place gone from
        /// chats.json too: its line reaches no bot).
        /// </summary>
        bool PlaceLine(IServerPlayer byPlayer, int channelId, string text)
        {
            if (!placesUp || channelId <= 0) return false;
            Place pl = places.Find(x => x.Group == channelId);
            if (pl == null) return false;
            if (!pl.Active) return true;
            long line = NextLine();
            foreach (ClaudeBotSystem b in PlaceBots(pl)) b.HearInPlace(byPlayer.PlayerName, null, text, pl, line, null, byPlayer);
            return true;
        }

        /// <summary>
        /// chat place=<key> from= text=: the admin panel's line in a place's chat, as if that player wrote it there: every
        /// player in its group sees "from: text", the bots who live there hear it (via "panel"), the chat log keeps it as
        /// "<group> | from: text". Answer: to — the names of those bots.
        /// </summary>
        JObject PlacePanelChat(JToken where, string from, string text)
        {
            string key = (Str(where) ?? "").Trim();
            if (key.Length == 0) throw new TaskFail("place=<key>: a village's number or base");
            if (!placesUp) throw new TaskFail("the places' chats are not up yet");
            Place pl = places.Find(x => x.Key == key && x.Active);
            if (pl == null) throw new TaskFail("no place " + key + " in chats.json");
            PlayerGroup g = ChatTabs.Ready ? ChatTabs.ById(pl.Group) : null;
            if (g == null) throw new TaskFail("no chat for place " + key + " yet");
            string esc = text.Replace("<", "&lt;").Replace(">", "&gt;");
            sapi.SendMessageToGroup(g.Uid, "<strong>" + from.Replace("<", "&lt;").Replace(">", "&gt;") + ":</strong> " + esc,
                EnumChatType.OthersMessage, "from: 0,withoutPrefix:" + esc);
            sapi.Logger.Chat(g.Uid + " | " + Br(from + ": " + text));
            IServerPlayer speaker = null;
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
                if (string.Equals(p.PlayerName, from, StringComparison.OrdinalIgnoreCase)) speaker = p as IServerPlayer;
            long line = NextLine();
            var to = new List<string>();
            foreach (ClaudeBotSystem b in PlaceBots(pl))
            {
                b.HearInPlace(from, null, text, pl, line, "panel", speaker);
                to.Add(b.Def.Name);
            }
            List<string> players = ChatTabs.OnlineMembers(g.Uid);
            return new JObject
            {
                ["msg"] = "said in the place chat «" + pl.Name + "»; " + (to.Count == 0 ? "no bot lives there" : "for " + string.Join(", ", to))
                    + "; players there online: " + (players.Count == 0 ? "none" : string.Join(", ", players)),
                ["to"] = new JArray(to.ToArray()),
                ["place"] = pl.Key,
                ["group"] = g.Uid,
                ["players"] = new JArray(players.ToArray()),
            };
        }
    }

    public partial class ClaudeBotSystem
    {
        internal Vec3d PlacePosition => bot != null && bot.Alive ? bot.ServerPos.XYZ : null;
        /// <summary>Whether say's to= means the chat of the bot's place: place (village, деревня, чат, посёлок).</summary>
        internal static bool IsPlaceWord(string to)
        {
            if (string.IsNullOrWhiteSpace(to)) return false;
            string t = BotManager.Low(to.Trim().TrimStart('@'));
            return t == "place" || t.StartsWith("place:") || t == "village" || t == "деревня" || t == "чат" || t == "поселок";
        }

        /// <summary>
        /// say to=place: the current settlement, falling back to home when away. to=place:key selects home or the
        /// current settlement explicitly. Residents, visitors and players in its group hear it; residency stays intact.
        /// </summary>
        internal string SayInPlace(string text, string to = null)
        {
            if (string.IsNullOrWhiteSpace(text)) return "nothing to say";
            text = text.Trim();
            string key = to != null && to.StartsWith("place:", StringComparison.OrdinalIgnoreCase) ? to.Substring(6) : null;
            Place pl = mgr == null ? null : mgr.SpeechPlace(this, key);
            if (pl == null) throw new TaskFail("I live in no place with a chat");
            PlayerGroup g = ChatTabs.Ready ? ChatTabs.ById(pl.Group) : null;
            if (g == null) throw new TaskFail("no chat for my place yet");
            string esc = Escape(text);
            string data = "from: " + (bot != null ? bot.EntityId : 0) + ",withoutPrefix:" + esc;
            sapi.SendMessageToGroup(g.Uid, Colored("<strong>" + Escape(botName) + ":</strong> " + esc), EnumChatType.OthersMessage, data);
            sapi.Logger.Chat(g.Uid + " | " + (botName + ": " + text).Replace("{", "{{").Replace("}", "}}"));
            long line = mgr.NextLine();
            var heard = new List<string>();
            foreach (ClaudeBotSystem b in mgr.PlaceBots(pl))
            {
                if (b == this) continue;
                b.HearInPlace(botName, this, text, pl, line, null, null);
                heard.Add(b.botName);
            }
            List<string> players = ChatTabs.OnlineMembers(g.Uid);
            var e = Ev("say", "text", text);
            e["place"] = pl.Key;
            e["placeName"] = pl.Name;
            e["channel"] = g.Uid;
            e["heard"] = new JArray(heard.ToArray());
            e["players"] = new JArray(players.ToArray());
            if (line > 0) e["line"] = line;
            Emit(e);
            if (bot != null) Hum(text);
            return "said in the place chat «" + pl.Name + "»: " + heard.Count + " bots, " + players.Count + " players there online";
        }

        /// <summary>A say step of a chain (Seq.cs): to=place into the place's chat (a note only if that fails; the chain goes on), else as always.</summary>
        void SayStep(JObject st, string tag, List<string> notes)
        {
            string text = (string)st["text"];
            if (!IsPlaceWord(NamesArg(st["to"])))
            {
                Say(text);
                return;
            }
            try
            {
                SayInPlace(text, NamesArg(st["to"]));
            }
            catch (TaskFail f)
            {
                notes.Add(tag + ": skipped (" + Clip(f.Message, 60) + ")");
            }
        }

        /// <summary>
        /// A line in the chat of this bot's place: of a player (player: online, or null), of the admin in the panel (via
        /// "panel") or of another bot who lives there (fromBot). The bot's brain gets it as said to it (why "place"); it
        /// answers there with say to=place, or not at all.
        /// </summary>
        internal void HearInPlace(string from, ClaudeBotSystem fromBot, string text, Place pl, long line, string via, IServerPlayer player)
        {
            var e = Ev("chat");
            e["from"] = from;
            if (fromBot != null) e["fromBot"] = fromBot.def.Id;
            e["text"] = text;
            e["channel"] = pl.Group;
            e["why"] = "place";
            e["place"] = pl.Key;
            e["placeName"] = pl.Name;
            e["toBot"] = true;
            if (line > 0) e["line"] = line;
            if (via != null) e["via"] = via;
            Entity who = fromBot != null ? fromBot.bot : player != null ? player.Entity : null;
            if (who != null)
            {
                e["pos"] = Arr(who.ServerPos.XYZ);
                if (bot != null) e["dist"] = Math.Round(who.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1);
            }
            if (fromBot == null)
            {
                double standing = Rep(from);
                e["rep"] = Math.Round(standing);
                e["repLevel"] = RepLevel(standing);
            }
            Emit(e);
        }
    }
}
