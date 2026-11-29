using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>
    /// A bot's own chat tab. The game shows every player group a player belongs to as a tab of the chat window, and a
    /// server line sent to that group turns the chat to the tab and opens it (the default client settings). So each bot
    /// has a group of its name; a right click on the bot makes the player a member, turns their chat to it and the bot
    /// greets them there. What a player writes in the tab goes to the bot only (the line is not passed round the group),
    /// and the bot's answers in it are for that player alone. Joining and the packets are the engine's own
    /// (ServerySystemPlayerGroups, ServerPlayerData): through reflection, as the mod compiler sees no engine. The groups of
    /// places' chats use them too (PlaceChat.cs).
    /// </summary>
    static partial class ChatTabs
    {
        static ICoreServerAPI sapi;
        static object groupsSystem, playerData;
        static MethodInfo sendGroup, sendGroups, gotoGroup;
        static FieldInfo dataDirty, groupsDirty;
        static PropertyInfo groupsById, memberships;

        internal static void Init(ICoreServerAPI api)
        {
            sapi = api;
            try
            {
                object server = api.World;
                Type st = server.GetType();
                var flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
                var systems = st.GetField("Systems", flags)?.GetValue(server) as Array;
                if (systems != null)
                {
                    foreach (object s in systems) if (s != null && s.GetType().Name == "ServerySystemPlayerGroups") groupsSystem = s;
                }
                if (groupsSystem != null)
                {
                    foreach (MethodInfo m in groupsSystem.GetType().GetMethods(flags))
                    {
                        int n = m.GetParameters().Length;
                        if (m.Name == "SendPlayerGroup" && n == 3) sendGroup = m;
                        else if (m.Name == "SendPlayerGroups" && n == 1) sendGroups = m;
                        else if (m.Name == "GotoGroup" && n == 2) gotoGroup = m;
                    }
                }
                playerData = st.GetField("PlayerDataManager", flags)?.GetValue(server);
                if (playerData != null)
                {
                    dataDirty = playerData.GetType().GetField("playerDataDirty", flags);
                    groupsDirty = playerData.GetType().GetField("playerGroupsDirty", flags);
                }
                groupsById = typeof(IGroupManager).GetProperty("PlayerGroupsById");
                memberships = typeof(IServerPlayerData).GetProperty("PlayerGroupMemberships");
            }
            catch (Exception e)
            {
                api.Logger.Warning("[ClaudeBot] chat tabs: " + e.Message);
            }
            if (!Ready) api.Logger.Warning("[ClaudeBot] chat tabs are off: the engine's player groups were not found");
        }

        internal static bool Ready => groupsSystem != null && sendGroup != null && playerData != null && groupsById != null && memberships != null;

        static void MarkGroups() { if (groupsDirty != null) groupsDirty.SetValue(playerData, true); }
        static void MarkData() { if (dataDirty != null) dataDirty.SetValue(playerData, true); }

        internal static PlayerGroup ById(int uid)
        {
            if (uid <= 0 || groupsById == null) return null;
            var d = groupsById.GetValue(sapi.Groups) as IDictionary;
            return d != null && d.Contains(uid) ? d[uid] as PlayerGroup : null;
        }

        /// <summary>The bot's group (made if it is not there; another name if a player's group already has this one).</summary>
        internal static PlayerGroup Ensure(int uid, string name)
        {
            PlayerGroup g = ById(uid);
            if (g != null) return g;
            string n = name;
            if (sapi.Groups.GetPlayerGroupByName(n) != null) n = name + " (бот)";
            g = new PlayerGroup { Name = n, OwnerUID = "", JoinPolicy = "inviteonly", CreatedDate = DateTime.Now.ToLongDateString() };
            sapi.Groups.AddPlayerGroup(g);
            MarkGroups();
            return g;
        }

        static IDictionary MembershipsOf(IServerPlayer p)
        {
            object sd = p == null ? null : p.ServerData;
            return sd == null ? null : memberships.GetValue(sd) as IDictionary;
        }

        internal static bool IsMember(IServerPlayer p, int uid)
        {
            IDictionary d = MembershipsOf(p);
            return d != null && d.Contains(uid);
        }

        /// <summary>The player joins the bot's group: a tab with the bot's name appears in their chat.</summary>
        internal static void Join(IServerPlayer p, PlayerGroup g)
        {
            object sd = p.ServerData;
            MethodInfo join = sd.GetType().GetMethod("JoinGroup", new[] { typeof(PlayerGroup), typeof(EnumPlayerGroupMemberShip) });
            object membership = join.Invoke(sd, new object[] { g, EnumPlayerGroupMemberShip.Member });
            var online = typeof(PlayerGroup).GetField("OnlinePlayers").GetValue(g) as IList;
            if (online != null && !online.Contains(p)) online.Add(p);
            MarkData();
            sendGroup.Invoke(groupsSystem, new object[] { p, g, membership });
        }

        /// <summary>Turns the player's chat window to the tab.</summary>
        internal static void Goto(IServerPlayer p, int uid)
        {
            if (gotoGroup != null) gotoGroup.Invoke(groupsSystem, new object[] { p, uid });
        }

        /// <summary>The bot was renamed: so is its tab (players online see it at once, the others when they come).</summary>
        internal static void Rename(PlayerGroup g, string name)
        {
            if (g == null || g.Name == name) return;
            if (sapi.Groups.GetPlayerGroupByName(name) != null) name += " (бот)";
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

        /// <summary>The bot left the list: so does its tab.</summary>
        internal static void Remove(PlayerGroup g)
        {
            if (g == null) return;
            sapi.Groups.RemovePlayerGroup(g);
            MarkGroups();
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
            {
                var p = pl as IServerPlayer;
                IDictionary d = MembershipsOf(p);
                if (d == null || !d.Contains(g.Uid)) continue;
                d.Remove(g.Uid);
                MarkData();
                if (sendGroups != null) sendGroups.Invoke(groupsSystem, new object[] { p });
            }
        }
    }

    public partial class ClaudeBotSystem
    {
        PlayerGroup tab;
        readonly Dictionary<string, double> greeted = new Dictionary<string, double>();
        // Players talking with the bot in its tab: the last word either way (Seconds). While that is fresh, whatever the
        // bot says goes to their tab (whichever way its brain spoke); after it, or when they part, their chat turns back
        // to the general tab by itself (with the mouse locked, as in immersive mode, a tab is hard to click away).
        readonly Dictionary<string, double> tabTalk = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        // Of those, the ones whose last word was said from afar (private messages): only silence ends their talk, not parting.
        readonly HashSet<string> tabFar = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        const double TabTalkSec = 150;
        IServerPlayer answerTab;            // set while a line from a tab is being answered at once (quick orders)
        string toldNote;                    // what became of the last tell said at once (the order's answer)

        /// <summary>The group of the bot's chat tab (BotDef.Group); 0 while chat tabs are off.</summary>
        internal int TabId => tab == null ? 0 : tab.Uid;

        internal void SetUpTab()
        {
            if (!ChatTabs.Ready) return;
            try
            {
                tab = ChatTabs.Ensure(def.Group, botName);
                if (tab.Uid != def.Group)
                {
                    def.Group = tab.Uid;
                    mgr.Changed();
                }
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] " + botName + ": no chat tab: " + e.Message);
            }
        }

        internal void RenameTab() { try { ChatTabs.Rename(tab, botName); } catch (Exception e) { Log("tab rename: " + e.Message); } }

        internal void RemoveTab() { try { ChatTabs.Remove(tab); } catch (Exception e) { Log("tab removal: " + e.Message); } tab = null; }

        /// <summary>The player is in the bot's group (made a member if not): false when there are no tabs.</summary>
        bool EnsureMember(IServerPlayer p)
        {
            if (tab == null) SetUpTab();
            if (tab == null || p == null) return false;
            try
            {
                if (!ChatTabs.IsMember(p, tab.Uid)) ChatTabs.Join(p, tab);
                return true;
            }
            catch (Exception e)
            {
                Log("tab join: " + e.Message);
                return false;
            }
        }

        /// <summary>
        /// A right click on the bot: the player gets the bot's tab, their chat turns to it, and the bot turns to them and
        /// greets them there (not more often than every half minute). Claude gets a "tab" event.
        /// </summary>
        internal void OpenTab(IServerPlayer p)
        {
            if (p == null) return;
            talkPartner = p.PlayerName;
            talkPartnerMs = sapi.World.ElapsedMilliseconds;
            PauseStroll(30);
            if (bot != null && p.Entity != null) Attend(p.Entity, 20);
            bool member = EnsureMember(p);
            if (member) TabWord(p.PlayerName, 0);       // (11.11: the chat is not turned to the tab — the bot answers in the general one)
            double last;
            if (!greeted.TryGetValue(p.PlayerName, out last) || Seconds - last > 30)
            {
                greeted[p.PlayerName] = Seconds;
                // A resident with a soul greets in its own words (the "tab" event wakes it): the body nods, and the tab
                // shows only the deal waiting and the links, not in its voice.
                if (!SoulMute("nod")) TellTo(p, Greeting(p), GreetingLinks(p));
                else if (member) TabLinks(p);
            }
            var e = Ev("tab");
            e["from"] = p.PlayerName;
            e["rep"] = Math.Round(Rep(p.PlayerName));
            e["repLevel"] = RepLevel(Rep(p.PlayerName));
            Emit(e);
        }

        // A bot's lines in its tab go as others' messages (10.11: «меня постоянно переключает на личные чаты»): the
        // game's client turns the chat to the tab of any line but another's (HudDialogChat: AutoChatOpenSelected skips only
        // OthersMessage and JoinLeave), so a Notification here pulled the player out of the general chat at every word. As
        // another's line the tab only lights up, as a player's private message does. The tab opens on the player's own act
        // (a click on the bot: OpenTab → Goto).
        /// <summary>
        /// A line for one player, wherever they are (no walking up): since 11.11 in the general chat, opening with their name
        /// («PlayerA, …»), seen by every player online. links: VTML put after the text as it is (the [Оплатить] links of
        /// deals), for that player alone.
        /// </summary>
        internal void TellTo(IServerPlayer p, string text, string links = null)
        {
            if (string.IsNullOrWhiteSpace(text) && string.IsNullOrEmpty(links)) return;
            text = text ?? "";
            if (p == null)
            {
                SayAloud(text);                         // nobody to tell it to
                return;
            }
            // 11.11: «чтобы НПС не отвечали в личку, а отвечали в общем, но с обращением к персонажу» — a line for
            // one player is said in the general chat, opening with their name; every player sees it, the links (a deal's
            // [Оплатить]) only the one it is for. The bot's tab stays for the player to write in; it gets no lines.
            string said = Addressed(p.PlayerName, text);
            string esc = Escape(said);
            string data = "from: " + (bot != null ? bot.EntityId : 0) + ",withoutPrefix:" + esc;
            string line = Colored("<strong>" + Escape(botName) + ":</strong> " + esc);
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers)
            {
                var sp = pl as IServerPlayer;
                if (sp == null || sp.ConnectionState != EnumClientState.Playing) continue;
                bool his = string.Equals(sp.PlayerUID, p.PlayerUID, StringComparison.Ordinal);
                // The players within TalkRange of the bot hear it, as players hear each other (11.11: «тоже 50 м»);
                // the one it is said to gets it wherever they are (an answer to them never lost).
                if (!his && (bot == null || sp.Entity == null || sp.Entity.ServerPos.Dimension != bot.ServerPos.Dimension
                             || sp.Entity.ServerPos.XYZ.DistanceTo(bot.ServerPos.XYZ) > TalkRange)) continue;
                sp.SendMessage(GlobalConstants.GeneralChatGroup, his && !string.IsNullOrEmpty(links) ? line + " " + links : line,
                    EnumChatType.OthersMessage, data);
            }
            double d = p.Entity != null && bot != null ? p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) : double.MaxValue;
            if (!string.Equals(talkPartner, p.PlayerName, StringComparison.OrdinalIgnoreCase)) partnerPanel = false;
            partnerPublic = true;                       // told in the general chat: the talk goes on there
            talkPartner = p.PlayerName;                 // a line to them: the talk goes on (Say: its nameless lines go to them)
            talkPartnerMs = sapi.World.ElapsedMilliseconds;
            sapi.Logger.Chat("0 | " + botName + " → " + p.PlayerName + ": " + said.Replace("{", "{{").Replace("}", "}}"));
            long ln = mgr != null ? mgr.NextLine() : 0;
            var e = Ev("say", "text", said);
            e["to"] = p.PlayerName;
            e["re"] = p.PlayerName;
            e["reHow"] = "reply";
            e["public"] = true;
            if (ln > 0) e["line"] = ln;
            Emit(e);
            if (d < 24) Attend(p.Entity, 15);
            if (d <= VoiceRange) Hum(text);             // face to face it murmurs; from afar it is a silent message
        }

        /// <summary>«Имя, текст» — unless the text already opens with the name (any case, «@» or not).</summary>
        static string Addressed(string name, string text)
        {
            string t = (text ?? "").TrimStart();
            string bare = t.TrimStart('@');
            if (bare.StartsWith(name, StringComparison.OrdinalIgnoreCase)
                && (bare.Length == name.Length || !char.IsLetterOrDigit(bare[name.Length]))) return t;
            return name + ", " + (t.Length > 1 && char.IsUpper(t[0]) && !char.IsUpper(t[1]) ? char.ToLower(t[0]) + t.Substring(1) : t);
        }

        /// <summary>
        /// A line for another bot alone, wherever it is: no line in anybody's chat (the admin panel shows it from the events);
        /// that bot hears it as said to it (its brain wakes). Both note it with one line number (the panel joins the two).
        /// </summary>
        internal void TellBot(ClaudeBotSystem to, string text)
        {
            long line = mgr != null ? mgr.NextLine() : 0;
            double d = DistanceToBot(to);
            to.HearBot(this, text, true, true, line, "private");
            var e = Ev("say", "text", text);
            e["to"] = to.botName;
            e["toBot"] = to.def.Id;
            e["private"] = true;
            if (line > 0) e["line"] = line;
            if (d < double.MaxValue) e["dist"] = Math.Round(d, 1);
            Emit(e);
            // Not its partner for that (Say): a nameless line after "Тихон, принеси дров", asked of it by a player, is the
            // answer to the player ("Попросил"). A bot becomes the partner when it speaks to this one (HearBot).
            if (d <= VoiceRange)
            {
                Attend(to.bot, 15);
                Hum(text);
            }
        }

        /// <summary>
        /// A line for one player or bot alone, wherever they are (Say, tell): a bot in the world hears it as said to it, a
        /// player online gets it in the bot's tab. Out of the game: the admin who wrote from the panel gets it there; a player
        /// known to the server (anyone at all with anyName) gets it as a letter when they come. Returns their name (with a
        /// note when it is not said at once), or null when nobody of that name can get it (WhyNot tells why).
        /// </summary>
        string PrivateTo(string name, string text, bool anyName)
        {
            if (string.IsNullOrWhiteSpace(name)) return null;
            name = name.Trim().TrimStart('@');
            Entity e = Someone(name);
            ClaudeBotSystem b = BotOf(e);
            if (b != null)
            {
                TellBot(b, text);
                return b.botName;
            }
            var ep = e as EntityPlayer;
            var p = ep != null && ep.Player != null ? PlayerByName(ep.Player.PlayerName) as IServerPlayer : null;
            if (p != null)
            {
                TellTo(p, text);
                return p.PlayerName;
            }
            string w = BotManager.Low(name);
            if (AnswersTo(w) || (mgr != null && mgr.IsAnyName(w))) return null;      // itself, or a bot out of the world
            if (partnerPanel && string.Equals(talkPartner, name, StringComparison.OrdinalIgnoreCase))
            {
                PanelReply(talkPartner, text);
                return talkPartner + " (in the admin panel)";
            }
            string known = null;
            try
            {
                IServerPlayerData pd = sapi.PlayerData.GetPlayerDataByLastKnownName(name);
                if (pd != null) known = pd.LastKnownPlayername;
            }
            catch
            {
            }
            if (known == null && !anyName) return null;
            Letter(known ?? name, text);
            return (known ?? name) + " (a letter: not in the game now)";
        }

        /// <summary>Why a private line cannot reach this name (the answer to a say to= or a tell that fails).</summary>
        string WhyNot(string name)
        {
            string w = BotManager.Low((name ?? "").Trim().TrimStart('@'));
            if (AnswersTo(w)) return "that is me";
            if (mgr != null)
            {
                foreach (ClaudeBotSystem b in mgr.Bots)
                {
                    if (b != this && b.AnswersTo(w)) return b.botName + " is not in the world now: it cannot hear me";
                }
            }
            return "no player or bot called " + name;
        }

        /// <summary>An answer to the admin who wrote from the panel and is not in the game: for the panel alone (its chat shows the events).</summary>
        void PanelReply(string to, string text)
        {
            var e = Ev("say", "text", text);
            e["to"] = to;
            e["private"] = true;
            e["via"] = "panel";
            Emit(e);
        }

        /// <summary>Names from an order: "Тихон", "Тихон,Ждана" or ["Тихон","Ждана"] -> "Тихон,Ждана"; none: null.</summary>
        static string NamesArg(JToken t)
        {
            if (t == null || t.Type == JTokenType.Null) return null;
            var arr = t as JArray;          // by index: the mod compiler cannot take JArray as an IEnumerable
            if (arr == null)
            {
                string s = ((string)t ?? "").Trim();
                return s.Length == 0 ? null : s;
            }
            var parts = new List<string>();
            for (int i = 0; i < arr.Count; i++)
            {
                string s = ((string)arr[i] ?? "").Trim();
                if (s.Length > 0) parts.Add(s);
            }
            return parts.Count == 0 ? null : string.Join(",", parts);
        }

        /// <summary>A word either way in the tab: the talk goes on; said from afar (over 24 m), parting will not end it, only silence.</summary>
        void TabWord(string player, double dist)
        {
            tabTalk[player] = Seconds;
            if (dist > 24) tabFar.Add(player);
            else tabFar.Remove(player);
        }

        /// <summary>A line of a player in the bot's tab: shown to them as their own (nobody else sees it) and heard by the bot.</summary>
        internal void HearInTab(IServerPlayer p, string message, string data, string text)
        {
            p.SendMessage(tab.Uid, message, EnumChatType.OwnMessage, data);
            TabWord(p.PlayerName, p.Entity != null && bot != null ? p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) : double.MaxValue);
            sapi.Logger.Chat(tab.Uid + " | " + p.PlayerName + " → " + botName + ": " + text.Replace("{", "{{").Replace("}", "}}"));
            HearChat(p, tab.Uid, text, true, true, "tab", mgr != null ? mgr.NextLine() : 0);
        }

        /// <summary>The player the bot talks with in its tab now (the latest, while it is fresh and they are online), or null.</summary>
        IServerPlayer TabPartner()
        {
            IServerPlayer best = null;
            double at = -1;
            foreach (var kv in tabTalk)
            {
                if (Seconds - kv.Value > TabTalkSec || kv.Value <= at) continue;
                var p = PlayerByName(kv.Key) as IServerPlayer;
                if (p == null) continue;
                best = p;
                at = kv.Value;
            }
            return best;
        }

        /// <summary>Every second: a talk in the tab that is over (quiet for a while, or they went apart) turns the chat back.</summary>
        void TabTalkTick()
        {
            if (tabTalk.Count == 0) return;
            foreach (string name in new List<string>(tabTalk.Keys))
            {
                var p = PlayerByName(name) as IServerPlayer;
                // Parting ends a talk held face to face; one held from afar (private messages) ends with silence alone.
                bool apart = !tabFar.Contains(name) && p != null && p.Entity != null && bot != null && p.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 24;
                if (p != null && Seconds - tabTalk[name] <= TabTalkSec && !apart) continue;
                tabTalk.Remove(name);
                tabFar.Remove(name);
                if (p != null) ChatTabs.Goto(p, 0);         // back to the general tab
            }
        }

        string Greeting(IServerPlayer p)
        {
            double r = Rep(p.PlayerName);
            if (r <= -60) return "Не о чем нам говорить.";
            string hi = r >= 20 ? "Рад" + G("", "а") + " тебя видеть, " : "Слушаю, ";
            string s = hi + p.PlayerName + ".";
            if (r <= -20) s = "Чего тебе, " + p.PlayerName + "?";
            Deal open = OpenDealOf(p.PlayerName);
            if (open != null && open.State == "offered") s += " Наш уговор ждёт оплаты: " + open.Text + ", " + PriceText(open.Price) + ".";
            else if (open != null) s += " Твой заказ: " + open.Text + " — " + DealStateText(open) + ".";
            return s;
        }

        /// <summary>The tab's links for this player (any: for a soul, whose standing with them is its own to weigh).</summary>
        string GreetingLinks(IServerPlayer p, bool any = false)
        {
            if (!any && Rep(p.PlayerName) <= -60) return null;
            var sb = new System.Text.StringBuilder();
            Deal open = OpenDealOf(p.PlayerName);
            if (open != null && open.State == "offered") sb.Append(Link(open.Price.Count == 0 ? "Принять" : "Оплатить", "pay " + open.Id)).Append(' ').Append(Link("Отказаться", "cancel " + open.Id)).Append(' ');
            if (offers.Count > 0 || wants.Count > 0) sb.Append(Link("Торговля", "trade"));
            return sb.Length == 0 ? null : sb.ToString().Trim();
        }

        /// <summary>
        /// A line of the tab's interface — a deal's terms, the trade list, why a click did nothing, their links — grey and
        /// without the bot's name: not said by it. For a resident with a soul, whose words are its own (Senses.cs SoulMute);
        /// no "say" event (nothing was said).
        /// </summary>
        internal void UiLine(IServerPlayer p, string text, string links = null)
        {
            if (p == null || (string.IsNullOrEmpty(text) && string.IsNullOrEmpty(links))) return;
            EnsureMember(p);                            // the tab stays: the player may write the bot there
            string line = (string.IsNullOrEmpty(text) ? "" : "<font color=\"#a0a0a0\"><i>" + Escape(text) + "</i></font>")
                + (string.IsNullOrEmpty(links) ? "" : " " + links);
            // (11.11: in the general chat, for this player alone — no private tab lines any more)
            p.SendMessage(GlobalConstants.GeneralChatGroup, line.Trim(), EnumChatType.OthersMessage, "from: 0");
        }

        /// <summary>For a soul, instead of the greeting: the deal waiting for the player and the links, as the tab's interface.</summary>
        void TabLinks(IServerPlayer p)
        {
            string links = GreetingLinks(p, true);
            Deal open = OpenDealOf(p.PlayerName);
            string text = null;
            if (open != null && open.State == "offered") text = "Уговор: " + open.Text + " — " + (open.Price.Count == 0 ? "даром" : PriceText(open.Price));
            else if (open != null) text = "Уговор: " + open.Text + " — " + DealStateText(open);
            UiLine(p, text, links);
        }

        /// <summary>
        /// A deal's answer to the player's click or line: said in the bot's voice; for a soul a grey line of the tab instead
        /// (ui, impersonal; null: none) and the soul hears of it — a deal event "refused" with why — to say what it will itself.
        /// </summary>
        void DealAnswer(IServerPlayer p, string said, string ui, string links, string why, Deal d = null)
        {
            if (!SoulOn)
            {
                TellTo(p, said, links);
                return;
            }
            if (ui != null || links != null) UiLine(p, ui, links);
            if (why == null) return;
            var e = Ev("deal");
            e["event"] = "refused";
            e["player"] = p.PlayerName;
            e["why"] = why;
            if (d != null) e["deal"] = d.ToJson();
            Emit(e);
        }

        /// <summary>A link that runs /cb for this bot when clicked (the game asks the player first, unless they turned that off).</summary>
        string Link(string label, string cmd) => "<a href=\"command:///cb " + cmd.Split(' ')[0] + " " + def.Id + (cmd.IndexOf(' ') > 0 ? cmd.Substring(cmd.IndexOf(' ')) : "") + "\">[" + label + "]</a>";

        // ---- lines from the admin panel ----

        /// <summary>
        /// hear from= text=: a line to this bot from the admin panel, as if that player wrote it in the bot's tab: nobody else
        /// gets it in the game (that player, if in the game, sees it in the bot's tab), the brain gets it as a chat event (via
        /// "panel"), and the bot answers them privately (in the tab; out of the game, in the panel: Say, PrivateTo). The
        /// chat log keeps it as "0 | PlayerA → Клод: ..." for the panel's chat. "Стоп" and "жди" are done at once; "за
        /// мной", "иди сюда" only with that player in the game (the bot goes to them).
        /// </summary>
        string HearFromPanel(JObject o)
        {
            string text = ((string)o["text"] ?? "").Trim();
            if (text.Length == 0) throw new TaskFail("text= what to say to the bot");
            if (text.Length > 500) text = text.Substring(0, 500);
            string from = ((string)o["from"] ?? "").Trim();
            if (from.Length == 0) from = "Админ";
            string shown = Escape(from) + " → " + Escape(botName) + ": " + Escape(text);
            // A quiet hint from the service (overseer, architect: from «[Служебно]») is for the resident's agent alone — no line in the
            // server's chat log, so the panel's chat feed has nothing to show as talk (26.11 «Тест-100», e3).
            bool quiet = from.Trim().Equals("[Служебно]", StringComparison.OrdinalIgnoreCase) || (bool?)o["internal"] == true;
            var speaker = quiet ? null : PlayerByName(from) as IServerPlayer;
            if (speaker != null && EnsureMember(speaker))
            {
                speaker.SendMessage(tab.Uid, "<strong>" + Escape(from) + "</strong> → " + Escape(botName) + ": " + Escape(text),
                    EnumChatType.OthersMessage, "from: 0,withoutPrefix:" + shown);
                TabWord(speaker.PlayerName, speaker.Entity != null && bot != null ? speaker.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ) : double.MaxValue);
            }
            if (!quiet) sapi.Logger.Chat("0 | " + (from + " → " + botName + ": " + text).Replace("{", "{{").Replace("}", "}}"));
            string quick = HearPanelLine(from, text, true, "panel", mgr != null ? mgr.NextLine() : 0);
            return quick != null ? "said to " + botName + "; done at once: " + quick : "said to " + botName;
        }

        /// <summary>
        /// A line from the admin panel as this bot hears it: said to it (toBot: its name, «все», «деревенские»…, or the line
        /// was for it alone) or only heard in the general chat. Said to it: the bot takes the speaker as the one it talks
        /// with (its answers go to them privately, to the panel when they are not in the game), "стоп" and "жди" at once,
        /// "за мной" with that player in the game. Returns what it did at once, or null.
        /// </summary>
        internal string HearPanelLine(string from, string text, bool toBot, string why, long line)
        {
            if (toBot)
            {
                talkPartner = from;
                talkPartnerMs = sapi.World.ElapsedMilliseconds;
                partnerPanel = true;
                partnerPublic = false;
                PauseStroll(30);
            }
            var e = Ev("chat");
            e["from"] = from;
            e["text"] = text;
            e["toBot"] = toBot;
            if (toBot && why != null) e["why"] = why;
            if (line > 0) e["line"] = line;
            e["via"] = "panel";                 // said in the admin panel, not in the game: say answers them privately
            double standing = Rep(from);
            e["rep"] = Math.Round(standing);
            e["repLevel"] = RepLevel(standing);
            var player = PlayerByName(from) as IServerPlayer;
            if (player != null && player.Entity != null)
            {
                e["pos"] = Arr(player.Entity.ServerPos.XYZ);
                if (bot != null) e["dist"] = Math.Round(player.Entity.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1);
            }
            string quick = null;
            // A resident with a soul: these words are the soul's to weigh, not done by the mod (as in HearChat).
            if (toBot && bot != null && bot.Alive && !SoulOn)
            {
                string t = Normalize(text);
                if (t == "стоп" || t == "стой" || t == "хватит" || t == "stop")
                {
                    StopAll("stopped from the admin panel by " + from);
                    PauseStroll(120);
                    Say("Стою.");
                    quick = "stop";
                }
                else if (t == "жди" || t == "жди здесь" || t == "wait")
                {
                    StopAll("told to wait from the admin panel by " + from);
                    StopStroll();
                    holding = true;
                    Say("Жду здесь.");
                    quick = "wait";
                }
                else if (player != null) quick = QuickReaction(player, text);       // follow, come: to the player in the game
            }
            if (quick != null) e["handled"] = quick;
            Emit(e);
            return quick;
        }

        // ---- telling someone something: privately, at once (walk=true: walking up to them first) ----

        /// <summary>Whom a tell order is for: player= (or to=), names by commas; by default the one the bot talks with.</summary>
        string TellWhom(JObject o) => NamesArg(o["player"]) ?? NamesArg(o["to"]) ?? Partner() ?? talkPartner;

        /// <summary>
        /// Order "tell": a line for a player or a bot alone, wherever they are, as a private message (a player gets it in the
        /// bot's tab, a bot hears it as said to it; nobody else gets anything). Several names by commas: each is told. Not in
        /// the game: kept as a letter, told when they come. walk=true: the bot first walks up to them (a job). True when it is
        /// done at once (no job needed); toldNote says to whom.
        /// </summary>
        bool TellOrder(JObject o)
        {
            string who = TellWhom(o);
            string text = (string)o["text"];
            if (string.IsNullOrWhiteSpace(who)) throw new TaskFail("tell whom? player=Name");
            if (string.IsNullOrWhiteSpace(text)) throw new TaskFail("tell what? text=...");
            bool walk = (bool?)o["walk"] ?? false;
            if (walk && who.IndexOf(',') < 0 && bot != null && bot.Alive)
            {
                Entity e = Someone(who);
                if (e != null && e.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 6) return false;      // a job: walks up first
            }
            var told = new List<string>();
            foreach (string n in who.Split(','))
            {
                if (n.Trim().Length == 0) continue;
                string r = PrivateTo(n.Trim(), text, true);
                if (r == null) throw new TaskFail(WhyNot(n.Trim()) + (told.Count > 0 ? " (told " + string.Join(", ", told) + ")" : ""));
                told.Add(r);
            }
            toldNote = "told " + string.Join(", ", told) + " privately";
            return true;
        }

        IEnumerable<object> TellSkill(string player, string text)
        {
            if (string.IsNullOrWhiteSpace(player)) throw new TaskFail("tell whom? player=Name");
            if (string.IsNullOrWhiteSpace(text)) throw new TaskFail("tell what? text=...");
            double until = Seconds + 120;
            Entity who = Someone(player);
            while (who != null && who.ServerPos.DistanceTo(bot.ServerPos.XYZ) > 3.5 && Seconds < until)
            {
                IEnumerator<object> walk = WalkTo(who.ServerPos.XYZ, 2.2, 6).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return walk.Current;
                }
                who = Someone(player);
            }
            if (who != null) FaceTowards(who.ServerPos.XYZ);
            string r = PrivateTo(player, text, true);       // a player in the tab, a bot privately, a letter if they left
            if (r == null) throw new TaskFail(WhyNot(player));
            double d = who == null ? -1 : who.ServerPos.DistanceTo(bot.ServerPos.XYZ);
            job.Status = d < 0 ? player + " is gone: " + r : d <= 4 ? "told " + r : "told " + r + " from " + N(d) + " m (could not get closer)";
        }

        // ---- letters: lines for players who are not in the game, told when they come ----

        readonly List<JObject> letters = new List<JObject>();

        void Letter(string player, string text)
        {
            letters.Add(new JObject { ["player"] = player, ["text"] = text, ["t"] = Math.Round(Now()) });
            while (letters.Count > 40) letters.RemoveAt(0);
            SaveMemory();
            var e = Ev("say", "text", text);           // for the brain and the panel: what they will be told when they come
            e["to"] = player;
            e["private"] = true;
            e["letter"] = true;
            Emit(e);
        }

        /// <summary>A player came into the game: the letters for them, in the bot's tab.</summary>
        internal void PlayerCame(IServerPlayer p)
        {
            ArrivedInGame(p);           // away till now: coming up to a soul is an arrival (Notices.cs)
            var mine = letters.FindAll(l => string.Equals((string)l["player"], p.PlayerName, StringComparison.OrdinalIgnoreCase));
            if (mine.Count == 0) return;
            foreach (JObject l in mine)
            {
                TellTo(p, "(пока тебя не было) " + (string)l["text"]);
                letters.Remove(l);
            }
            SaveMemory();
        }

        // ---- the bot's voice, for any line ----

        void Hum(string text)
        {
            if (bot == null) return;
            int notes = Math.Min(7, 1 + text.Length / 12);
            AssetLocation voice = Voice;
            float basePitch = VoicePitch;
            for (int i = 0; i < notes; i++)
            {
                float pitch = basePitch * (0.85f + (float)sapi.World.Rand.NextDouble() * 0.35f);
                sapi.Event.RegisterCallback(dt =>
                {
                    if (bot != null) sapi.World.PlaySoundAt(voice, bot, null, pitch, 16f, 0.45f);
                }, 30 + i * 160);
            }
            if (job == null)
            {
                PlayAnim("talk");
                sapi.Event.RegisterCallback(dt => StopAnim("talk"), 400 + notes * 160);
            }
        }
    }
}
