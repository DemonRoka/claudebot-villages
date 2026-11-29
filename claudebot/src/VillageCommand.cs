using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>
    /// /деревня (alias /village): a player's word about their village (10.11: «игрок должен самостоятельно иметь
    /// возможность заложить место для деревни особой командой в чате. Это место, где он сейчас стоит, указывается как точка
    /// деревни, и НПС, что к нему привязаны, начинают возрождаться там»). «/деревня здесь [название]» lays the point of the
    /// village where the player stands — the elder moves it, a player the admin let found one founds it there; «/деревня» says
    /// which village is theirs and where its point is. The village board is the Python side's (claudebot/village.py
    /// player_command): the request goes to claudebots/village-cmds/in/&lt;id&gt;.json, the villages' service answers into
    /// village-cmds/out/&lt;id&gt;.json, and the answer is told to the player in the chat they wrote in.
    /// </summary>
    internal static class VillageCommand
    {
        const int MaxText = 200;
        const double Patience = 20;     // seconds without the service's answer: the player hears that nobody answers

        sealed class Wait
        {
            internal string Uid;
            internal int Group;
            internal DateTime At;
            internal bool Warned;
        }

        const double GiveUp = 600;      // seconds: the answer is not waited for any more

        static readonly Dictionary<string, Wait> waiting = new Dictionary<string, Wait>();
        static long seq;

        static string Box(string sub) => Path.Combine(GamePaths.DataPath, "claudebots", "village-cmds", sub);

        internal static void RegisterCommands(ICoreServerAPI api)
        {
            CommandArgumentParsers parsers = api.ChatCommands.Parsers;
            IChatCommand cmd = null;
            try
            {
                cmd = api.ChatCommands.Create("деревня");
            }
            catch (Exception e)
            {
                api.Logger.Warning("[ClaudeBot] /деревня not registered (" + Braces(e.Message) + "): /village only");
            }
            if (cmd == null)
            {
                if (api.ChatCommands.Get("village") != null)
                {
                    api.Logger.Warning("[ClaudeBot] /village is taken by another command: no command for the elders");
                    return;
                }
                cmd = api.ChatCommands.Create("village");
            }
            else if (api.ChatCommands.Get("village") == null) cmd.WithAlias("village");
            cmd.WithDescription("Твоя деревня: «/деревня» — какая и где её точка; «/деревня здесь [название]» — заложить точку деревни там, где стоишь (староста)")
               .RequiresPrivilege(Privilege.chat)
               .RequiresPlayer()
               .WithArgs(parsers.OptionalAll("text"))
               .HandleWith(args =>
               {
                   var p = args.Caller.Player as IServerPlayer;
                   if (p == null || p.Entity == null) return TextCommandResult.Error("только игроку в мире");
                   string text = ((args[0] as string) ?? "").Trim();
                   if (text.Length > MaxText) text = text.Substring(0, MaxText);
                   var pos = p.Entity.ServerPos;
                   string id = DateTime.UtcNow.ToString("yyyyMMddHHmmssfff") + "-" + (++seq);
                   var o = new JObject
                   {
                       ["id"] = id,
                       ["t"] = Math.Round(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0, 2),
                       ["player"] = p.PlayerName,
                       ["uid"] = p.PlayerUID,
                       ["text"] = text,
                       ["pos"] = new JArray(Math.Round(pos.X, 2), Math.Round(pos.Y, 2), Math.Round(pos.Z, 2)),
                   };
                   try
                   {
                       Directory.CreateDirectory(Box("in"));
                       string path = Path.Combine(Box("in"), id + ".json");
                       File.WriteAllText(path + ".tmp", o.ToString(Formatting.None));
                       File.Move(path + ".tmp", path);
                   }
                   catch (Exception e)
                   {
                       api.Logger.Warning("[ClaudeBot] /деревня not written: " + Braces(e.Message));
                       return TextCommandResult.Error("не записалось: " + e.Message);
                   }
                   lock (waiting) waiting[id] = new Wait { Uid = p.PlayerUID, Group = args.Caller.FromChatGroupId, At = DateTime.UtcNow };
                   api.Logger.Notification("[ClaudeBot] /деревня " + Braces(text) + " от " + Braces(p.PlayerName));
                   return TextCommandResult.Success();
               });
            api.Event.RegisterGameTickListener(TickWatch.Watched("village commands", dt => Poll(api)), 500);
            api.Event.RegisterGameTickListener(TickWatch.Watched("elder spawns", dt => ElderSpawns(api, false)), 2000);
            // Not on PlayerJoin: the client is still on «connecting» then, and the player data the spawn's change sends
            // crashed it (11.11 the elder, the elder of «валундрагм»: four tries to come in, each «NullReferenceException
            // in HudMouseTools.OnOwnPlayerDataReceived»). PlayerReady: the client is loaded and the character chosen.
            api.Event.PlayerReady += p => ElderSpawns(api, true);
        }

        // ---- the elder comes back at the village's point (11.11: «игрок, который является старостой деревни, должен
        // спавниться в точке центра деревни, как и НПС»). claudebots/elder-spawns.json {"elders": {name: [x, y|null, z]}} is
        // the service's (village.elder_spawns); the player's own spawn point is set to it — the game brings them back there
        // after a death, as a temporal gear's would. A player no longer an elder gets theirs cleared (only one set here).

        static DateTime spawnsAt = DateTime.MinValue;
        static JObject spawns;
        static readonly Dictionary<string, string> spawnSet = new Dictionary<string, string>();   // player name → "x y z" set

        static void ElderSpawns(ICoreServerAPI api, bool joined)
        {
            try
            {
                string path = Path.Combine(GamePaths.DataPath, "claudebots", "elder-spawns.json");
                if (!File.Exists(path)) return;
                DateTime at = File.GetLastWriteTimeUtc(path);
                bool fresh = at != spawnsAt;
                if (fresh)
                {
                    spawns = JObject.Parse(File.ReadAllText(path))["elders"] as JObject ?? new JObject();
                    spawnsAt = at;
                }
                if (!fresh && !joined) return;
                foreach (IPlayer pl in api.World.AllOnlinePlayers)
                {
                    var p = pl as IServerPlayer;
                    if (p == null || p.ConnectionState != EnumClientState.Playing) continue;    // (one still connecting: later)
                    JArray s = null;
                    foreach (var kv in spawns)
                        if (string.Equals(kv.Key, p.PlayerName, StringComparison.OrdinalIgnoreCase)) s = kv.Value as JArray;
                    string had;
                    spawnSet.TryGetValue(p.PlayerName, out had);
                    if (s != null && s.Count == 3)
                    {
                        int x = (int)s[0], z = (int)s[2];
                        int? y = s[1].Type == JTokenType.Null ? (int?)null : (int)s[1];
                        string key = x + " " + (y.HasValue ? y.Value.ToString() : "-") + " " + z;
                        if (key == had && !joined) continue;
                        p.SetSpawnPosition(new PlayerSpawnPos(x, y, z));
                        spawnSet[p.PlayerName] = key;
                        api.Logger.Notification("[ClaudeBot] elder " + p.PlayerName + ": spawn at the village's point " + key);
                    }
                    else if (had != null)
                    {
                        p.ClearSpawnPosition();
                        spawnSet.Remove(p.PlayerName);
                        api.Logger.Notification("[ClaudeBot] " + p.PlayerName + " is no elder now: own spawn point cleared");
                    }
                }
            }
            catch (Exception e)
            {
                api.Logger.Warning("[ClaudeBot] elder spawns: " + Braces(e.Message));
            }
        }

        /// <summary>The service's answers to the players (village-cmds/out), and «nobody answers» for one waited too long.</summary>
        static void Poll(ICoreServerAPI api)
        {
            lock (waiting)
            {
                if (waiting.Count == 0) return;
            }
            string[] files;
            try
            {
                files = Directory.Exists(Box("out")) ? Directory.GetFiles(Box("out"), "*.json") : new string[0];
            }
            catch (Exception)
            {
                files = new string[0];
            }
            foreach (string f in files)
            {
                string id = Path.GetFileNameWithoutExtension(f);
                Wait w;
                lock (waiting)
                {
                    if (!waiting.TryGetValue(id, out w)) continue;      // another server's, or one we gave up on: left as is
                    waiting.Remove(id);
                }
                string text;
                try
                {
                    text = (string)JObject.Parse(File.ReadAllText(f))["text"] ?? "";
                    File.Delete(f);
                }
                catch (Exception e)
                {
                    text = "ответ не прочитался: " + e.Message;
                }
                Tell(api, w, text);
            }
            var late = new List<string>();
            lock (waiting)
            {
                foreach (var kv in waiting)
                {
                    double s = (DateTime.UtcNow - kv.Value.At).TotalSeconds;
                    if (s > GiveUp) late.Add(kv.Key);
                    else if (s > Patience && !kv.Value.Warned)
                    {
                        kv.Value.Warned = true;     // still waited for: the answer comes when the service is up again
                        Tell(api, kv.Value, "Служба жителей пока не отвечает — команда записана, ответ придёт, когда она заработает (уголок админа должен быть запущен).");
                    }
                }
                foreach (string id in late) waiting.Remove(id);
            }
        }

        static void Tell(ICoreServerAPI api, Wait w, string text)
        {
            var p = api.World.PlayerByUid(w.Uid) as IServerPlayer;
            if (p == null || p.ConnectionState != EnumClientState.Playing) return;
            p.SendMessage(w.Group, Vtml(text), EnumChatType.Notification);
        }

        static string Vtml(string s) => (s ?? "").Replace("<", "&lt;").Replace(">", "&gt;");

        static string Braces(string s) => (s ?? "").Replace("{", "{{").Replace("}", "}}");
    }
}
