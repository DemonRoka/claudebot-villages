using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.API.Util;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        /// <summary>Where its marker goes on the players' world map: the body, or null while it is out of the world or dead.</summary>
        internal Vec3d MapPos => bot != null && bot.Alive ? bot.ServerPos.XYZ : null;

        /// <summary>The body its marker follows (the clients draw it where they see the body), or null as MapPos.</summary>
        internal Entity MapBody => bot != null && bot.Alive ? bot : null;

        /// <summary>What it is doing, in a few words, for the marker's caption.</summary>
        internal string MapDoing()
        {
            if (job != null)
            {
                if ((job.Id ?? "").StartsWith("idle")) return "возвращается к себе";
                string verb = job.Verb == "seq" && job.Args != null ? (string)job.Args["label"] ?? "seq" : job.Verb ?? "";
                string ru;
                return BotMap.Doing.TryGetValue(verb, out ru) ? ru : verb;
            }
            return strolling ? "гуляет" : "свободен";
        }
    }

    /// <summary>
    /// The bots on the players' world map and minimap, in their chat colours, so a player can follow where they go.
    /// Clients need nothing: since 22.10 (the player: «иконки нпс … ту же иконку что и игрок и олень») a bot is the game's
    /// own player figure, turned where the bot looks, as the game draws a player's own mount: the "Owned Creatures" layer
    /// (OwnedEntityMapLayer) draws every entry of the ownership packet (channel "entityownership") the server sends the
    /// player. Each player online gets the game's own entries (the mount the medallion claimed) and one per bot in the
    /// world (Group + bot id), sent again when one moved or changed, and every 15 s (the game sends its own list alone on
    /// a claim). A loaded bot is drawn where the client sees its body, a far one where the last packet put it, held at
    /// the map's edge when out of view (the layer's way). Hovering shows "Имя · что делает" and the game's own line
    /// «Принадлежит вам» (its text, the clients' language). Nothing of it gets into the savegame.
    /// /botmap turns them off for the player, and on again; kept per player in the savegame.
    /// Before 22.10 they were waypoints (trader icon): ones a crash left in the save are dropped at start.
    /// </summary>
    public class BotMap : ModSystem
    {
        const string Tag = "claudebot-map-";        // guid prefix of the old waypoint markers
        const string Key = "claudebot-map";         // the players' choices in the savegame
        const string Group = "claudebot-";          // our entries in the ownership packet: Group + bot id
        const double Refresh = 15;                  // seconds: sent again though nothing changed

        internal static readonly Dictionary<string, string> Doing = new Dictionary<string, string>
        {
            ["goto"] = "идёт", ["come"] = "идёт к игроку", ["follow"] = "идёт за игроком", ["go"] = "идёт", ["gohome"] = "идёт домой",
            ["chop"] = "рубит лес", ["woodcut"] = "рубит лес", ["firewood"] = "заготавливает дрова", ["strip"] = "обрывает листву",
            ["sticks"] = "собирает палки", ["plant"] = "сажает деревья", ["replant"] = "сажает деревья",
            ["mow"] = "косит", ["hay"] = "косит сено", ["reeds"] = "режет тростник", ["till"] = "пашет", ["sow"] = "сеет",
            ["harvest"] = "собирает урожай", ["farm"] = "работает на огороде", ["feed"] = "кормит животных", ["feedall"] = "кормит животных",
            ["mine"] = "добывает камень", ["dig"] = "копает", ["digclay"] = "копает глину", ["stones"] = "собирает камни",
            ["flint"] = "ищет кремень", ["knap"] = "откалывает камень", ["pan"] = "промывает гравий", ["cobble"] = "делает булыжник",
            ["pathblocks"] = "делает дорожку",
            ["build"] = "строит", ["lay"] = "строит", ["putdoor"] = "ставит дверь", ["putbed"] = "ставит кровать", ["construct"] = "строит", ["beam"] = "ставит балки", ["road"] = "мостит дорогу",
            ["roadto"] = "мостит дорогу", ["sign"] = "ставит табличку", ["signpost"] = "ставит указатель", ["label"] = "подписывает склад",
            ["site"] = "выбирает место", ["design"] = "чертит дом", ["chisel"] = "работает долотом",
            ["craft"] = "мастерит", ["form"] = "лепит из глины", ["kiln"] = "обжигает посуду", ["charcoal"] = "жжёт уголь",
            ["smelt"] = "плавит металл", ["smith"] = "куёт", ["quench"] = "закаляет", ["temper"] = "отпускает металл",
            ["campfire"] = "разводит костёр", ["roast"] = "жарит еду", ["fireout"] = "достаёт из костра", ["meal"] = "варит еду", ["cook"] = "готовит", ["eat"] = "ест",
            ["getfood"] = "ищет еду",
            ["store"] = "несёт на склад", ["storeall"] = "раскладывает по складам", ["compact"] = "складывает стопки", ["take"] = "берёт со склада", ["fetch"] = "берёт со склада",
            ["restock"] = "пополняет запасы", ["supplies"] = "собирает припасы", ["give"] = "передаёт вещи", ["pickup"] = "подбирает вещи",
            ["stash"] = "убирает инструменты", ["hang"] = "вешает инструменты", ["tool"] = "ищет инструмент", ["tools-away"] = "убирает инструменты",
            ["wear"] = "надевает рюкзак", ["unwear"] = "снимает сумку", ["climb"] = "лезет по лестнице", ["steps"] = "ставит и снимает ступени",
            ["survey"] = "осматривает округу", ["scan"] = "осматривает породу", ["inspect"] = "осматривается", ["look"] = "осматривается",
            ["find"] = "ищет", ["stock"] = "проверяет запасы", ["map"] = "осматривается",
            ["ores"] = "собирает руду", ["oredig"] = "копает жилу", ["copper"] = "собирает медь", ["vein"] = "копает жилу",
            ["say"] = "говорит", ["tell"] = "говорит", ["greet"] = "здоровается", ["thank"] = "благодарит", ["emote"] = "говорит",
            ["deal"] = "торгуется", ["offer"] = "торгуется", ["barter"] = "торгует у торговца", ["wait"] = "ждёт", ["place"] = "переносится", ["tp"] = "переносится",
        };

        static readonly FieldInfo LayersField = typeof(WorldMapManager).GetField("MapLayers");
        static readonly FieldInfo PointsField = typeof(WaypointMapLayer).GetField("Waypoints");
        // Dictionary-typed members of the game's: by reflection (the game's compiler cannot take them in a signature)
        static readonly FieldInfo OwnersField = typeof(ModSystemEntityOwnership).GetField("OwnerShipsByPlayerUid");
        static readonly FieldInfo PacketField = typeof(EntityOwnershipPacket).GetField("OwnerShipByGroup");

        ICoreServerAPI sapi;
        BotManager mgr;
        ModSystemEntityOwnership owners;
        IServerNetworkChannel channel;
        readonly Dictionary<string, string> sent = new Dictionary<string, string>();          // per player: what their map shows now
        readonly Dictionary<string, double> sentAt = new Dictionary<string, double>();        // per player: when it was sent
        JObject prefs = new JObject();      // player uid -> {"off": true}

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            api.Event.SaveGameLoaded += LoadPrefs;
            api.Event.GameWorldSave += () => sapi.WorldManager.SaveGame.StoreData(Key, Encoding.UTF8.GetBytes(prefs.ToString(Formatting.None)));
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, Begin);
            api.Event.PlayerJoin += p => sent.Remove(p.PlayerUID);
            api.ChatCommands.Create("botmap")
                .WithDescription("Bots on your world map: /botmap turns them off, and on again")
                .RequiresPrivilege(Privilege.chat)
                .RequiresPlayer()
                .WithArgs(api.ChatCommands.Parsers.OptionalWord("what"))
                .HandleWith(OnCommand);
        }

        void Begin()
        {
            mgr = sapi.ModLoader.GetModSystem<BotManager>();
            owners = sapi.ModLoader.GetModSystem<ModSystemEntityOwnership>();
            channel = sapi.Network.GetChannel("entityownership");
            DropOldMarkers();
            if (mgr == null || owners == null || channel == null || OwnersField == null || PacketField == null)
            {
                sapi.Logger.Warning("[ClaudeBot] no ownership map layer here: the bots will not be on the players' maps");
                channel = null;
                return;
            }
            sapi.Event.RegisterGameTickListener(TickWatch.Watched("bot map", Tick), 1000);
        }

        /// <summary>The waypoints the bots were before 22.10, left in the savegame by a crash (a save ran without them).</summary>
        void DropOldMarkers()
        {
            var maps = sapi.ModLoader.GetModSystem<WorldMapManager>();
            var layers = maps == null || LayersField == null ? null : LayersField.GetValue(maps) as System.Collections.IList;
            if (layers == null || PointsField == null) return;
            foreach (object l in layers)
            {
                var list = l is WaypointMapLayer w ? PointsField.GetValue(w) as List<Waypoint> : null;
                int stale = list == null ? 0 : list.RemoveAll(p => p != null && p.Guid != null && p.Guid.StartsWith(Tag));
                if (stale > 0) sapi.Logger.Notification("[ClaudeBot] map: " + stale + " old bot marker(s) dropped");
            }
        }

        // ---- every second ----

        void Tick(float dt)
        {
            try
            {
                Update();
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] map: " + e);
            }
        }

        void Update()
        {
            if (channel == null) return;
            var all = OwnersField.GetValue(owners) as Dictionary<string, Dictionary<string, EntityOwnership>>;
            double now = sapi.World.ElapsedMilliseconds / 1000.0;
            var online = new HashSet<string>();
            var viewers = new List<IServerPlayer>();
            foreach (IPlayer ip in sapi.World.AllOnlinePlayers)
            {
                var p = ip as IServerPlayer;
                if (p != null && p.ConnectionState == EnumClientState.Playing) viewers.Add(p);
            }
            // A test server (claudebot-debug.txt) has no players: a made-up one's packet is put through the game's serializer.
            if (viewers.Count == 0 && System.IO.File.Exists(System.IO.Path.Combine(GamePaths.DataPath, "claudebot-debug.txt"))) viewers.Add(null);
            int shown = 0;
            foreach (IServerPlayer p in viewers)
            {
                string uid = p == null ? "claudebot-test-viewer" : p.PlayerUID;
                online.Add(uid);
                // the game's own entries first (its mount): the packet replaces the client's whole list
                var list = new Dictionary<string, EntityOwnership>();
                Dictionary<string, EntityOwnership> own;
                if (all != null && all.TryGetValue(uid, out own) && own != null)
                    foreach (KeyValuePair<string, EntityOwnership> kv in own) list[kv.Key] = kv.Value;
                var sig = new StringBuilder();
                foreach (KeyValuePair<string, EntityOwnership> kv in list) sig.Append(kv.Key).Append(' ').Append(kv.Value?.EntityId).Append(';');
                if (!((bool?)Pref(uid)?["off"] ?? false))
                {
                    foreach (ClaudeBotSystem b in mgr.Bots)
                    {
                        Entity e = b.MapBody;
                        if (e == null) continue;
                        var o = new EntityOwnership
                        {
                            EntityId = e.EntityId,
                            Pos = e.ServerPos.Copy(),
                            Name = b.Def.Name + " · " + b.MapDoing(),
                            Color = ColorOf(b.Def.Color)
                        };
                        list[Group + b.Def.Id] = o;
                        shown++;
                        sig.Append(Group).Append(b.Def.Id).Append(' ').Append(o.Name).Append(' ').Append(o.Color);
                        // a near one the client draws where it sees the body; a far one where the packet puts it: a step
                        // of 8 blocks or a turn sends it again
                        if (p?.Entity == null || p.Entity.ServerPos.HorDistanceTo(o.Pos) > 96)
                            sig.Append(' ').Append((int)Math.Floor(o.Pos.X / 8)).Append(',').Append((int)Math.Floor(o.Pos.Z / 8))
                               .Append(' ').Append((int)Math.Floor(o.Pos.Yaw));
                        sig.Append(';');
                    }
                }
                string was;
                double at;
                if (sent.TryGetValue(uid, out was) && was == sig.ToString() && sentAt.TryGetValue(uid, out at) && now - at < Refresh) continue;
                var packet = new EntityOwnershipPacket();
                PacketField.SetValue(packet, list);
                if (p != null) channel.SendPacket(packet, p);
                else sapi.Logger.Notification("[ClaudeBot] map: test packet, " + list.Count + " entries, "
                    + SerializerUtil.Serialize(packet).Length + " bytes: " + sig);
                sent[uid] = sig.ToString();
                sentAt[uid] = now;
            }
            foreach (string uid in new List<string>(sent.Keys)) if (!online.Contains(uid)) { sent.Remove(uid); sentAt.Remove(uid); }
            if (shown != logged)
            {
                logged = shown;
                sapi.Logger.Notification("[ClaudeBot] map: " + shown + " bot marker(s) for " + online.Count + " player(s)");
            }
        }

        int logged = -1;

        /// <summary>The bot's colour for the game ("#rrggbb"), white for none or a bad one.</summary>
        static string ColorOf(string hex)
        {
            try
            {
                if (hex != null && hex.Length == 7 && hex[0] == '#')
                {
                    ColorUtil.Hex2Int(hex);
                    return hex;
                }
            }
            catch (FormatException) { }
            return "#ffffff";
        }

        // ---- the players' choices ----

        void LoadPrefs()
        {
            try
            {
                byte[] data = sapi.WorldManager.SaveGame.GetData(Key);
                if (data != null) prefs = JObject.Parse(Encoding.UTF8.GetString(data));
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot read the players' bot map settings: " + e.Message);
            }
        }

        JObject Pref(string uid) => prefs[uid] as JObject;

        TextCommandResult OnCommand(TextCommandCallingArgs args)
        {
            var p = args.Caller.Player as IServerPlayer;
            if (p == null) return TextCommandResult.Error("only for a player");
            if (channel == null) return TextCommandResult.Error("Карты ботов на этом сервере нет.");
            string what = (args[0] as string ?? "").Trim().ToLowerInvariant();
            string uid = p.PlayerUID;
            JObject pr = Pref(uid);
            if (pr == null) prefs[uid] = pr = new JObject();
            pr.Remove("hide");      // the per-bot lists of the waypoint days
            pr.Remove("pin");
            int n = 0;
            foreach (ClaudeBotSystem b in mgr.Bots) if (b.MapBody != null) n++;
            bool off = (bool?)pr["off"] ?? false;
            sent.Remove(uid);
            if (what == "off" || (what != "on" && !off))
            {
                pr["off"] = true;
                return TextCommandResult.Success("Боты на карте выключены. Включить снова: /botmap");
            }
            pr.Remove("off");
            return TextCommandResult.Success("Боты на карте: " + n + " в мире. Выключить: /botmap");
        }
    }
}
