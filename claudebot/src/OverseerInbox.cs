using System;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>
    /// Words to the Смотритель, the village's overseer (not a bot: claudebot/overseer.py), are the system's (12.10, the
    /// admin's wish: no ordinary NPC sees or counts them). A player's line in the general chat or in a bot's tab whose first
    /// word is «Смотритель» in any case (смотрителю, смотрителя…; or «@смотритель») is taken out of the chat (BotManager.OnChat):
    /// nobody else sees it, no bot hears it, it is in no bot's events; it goes to claudebots/overseer/inbox.jsonl, one JSON
    /// line {t, player, uid, text, pos, via}, and its author alone gets «Смотритель записал: «…»». The same from the command
    /// /смотритель <текст> (alias /watch) and from the admin panel's line to everyone (chat order, via "panel").
    /// </summary>
    internal static class OverseerInbox
    {
        internal const string Hint = "Напишите после слова «Смотритель», что случилось";
        const int MaxText = 1000;

        /// <summary>Whether a line is for the overseer: its first word starts with «смотрител» (any case), or is «@смотритель». rest: what follows it.</summary>
        internal static bool Addressed(string text, out string rest)
        {
            rest = null;
            if (string.IsNullOrEmpty(text)) return false;
            int i = 0, n = text.Length;
            while (i < n && char.IsWhiteSpace(text[i])) i++;
            if (i < n && text[i] == '@') i++;
            int w = i;
            while (i < n && char.IsLetter(text[i])) i++;
            // «смотрящий» too (13.11 «Проба» e64: the elder's «смотрящий почему они не работают» went to the residents)
            string head = i == w ? "" : text.Substring(w, i - w).ToLowerInvariant();
            if (!head.StartsWith("смотрител", StringComparison.Ordinal) && !head.StartsWith("смотрящ", StringComparison.Ordinal)) return false;
            while (i < n && (char.IsWhiteSpace(text[i]) || ",:;.!?—–-".IndexOf(text[i]) >= 0)) i++;
            rest = text.Substring(i).Trim();
            return true;
        }

        /// <summary>
        /// The line into claudebots/overseer/inbox.jsonl (the folder made when missing); the answer for the one who wrote it
        /// (the hint when there is nothing after the word). channel: the chat group it was written in (a bot's tab), 0 for the
        /// general chat or none.
        /// </summary>
        internal static string Record(ICoreServerAPI api, string player, string uid, Vec3d pos, string text, string via, int channel = 0)
        {
            text = (text ?? "").Trim();
            if (text.Length == 0) return Hint;
            if (text.Length > MaxText) text = text.Substring(0, MaxText);
            var o = new JObject
            {
                ["t"] = Math.Round(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0, 2),
                ["player"] = player,
                ["uid"] = uid != null ? (JToken)uid : JValue.CreateNull(),
                ["text"] = text,
                ["pos"] = pos != null ? (JToken)new JArray(Math.Round(pos.X, 1), Math.Round(pos.Y, 1), Math.Round(pos.Z, 1)) : JValue.CreateNull(),
                ["via"] = via,
            };
            if (channel > 0) o["channel"] = channel;
            try
            {
                string dir = Path.Combine(GamePaths.DataPath, "claudebots", "overseer");
                Directory.CreateDirectory(dir);
                File.AppendAllText(Path.Combine(dir, "inbox.jsonl"), o.ToString(Formatting.None) + "\n");
            }
            catch (Exception e)
            {
                api.Logger.Warning("[ClaudeBot] overseer inbox not written: " + Braces(e.Message));
                return "Смотритель не смог записать сообщение (" + e.Message + ")";
            }
            api.Logger.Notification("[ClaudeBot] overseer (" + via + "): " + Braces(player + ": " + text));
            return "Смотритель записал: «" + text + "»";
        }

        /// <summary>
        /// A player's chat line to the overseer (BotManager.OnChat, after it has taken the line out of the chat): shown back to
        /// its author alone as their own (the game shows nothing of a line taken out), recorded, the answer to them alone in
        /// the same chat (the general one, or the bot's tab it was written in).
        /// </summary>
        internal static void FromChat(ICoreServerAPI api, IServerPlayer p, int channel, string message, string data, string rest)
        {
            p.SendMessage(channel, message, EnumChatType.OwnMessage, data);
            string answer = Record(api, p.PlayerName, p.PlayerUID, p.Entity != null ? p.Entity.ServerPos.XYZ : null, rest, "chat", channel);
            p.SendMessage(channel, Vtml(answer), EnumChatType.Notification);
        }

        /// <summary>/смотритель &lt;текст&gt; (alias /watch, unless another mod has that name): any player who may chat.</summary>
        internal static void RegisterCommands(ICoreServerAPI api)
        {
            CommandArgumentParsers parsers = api.ChatCommands.Parsers;
            IChatCommand cmd = null;
            try
            {
                cmd = api.ChatCommands.Create("смотритель");
            }
            catch (Exception e)
            {
                api.Logger.Warning("[ClaudeBot] /смотритель not registered (" + Braces(e.Message) + "): /watch only");
            }
            if (cmd == null)
            {
                if (api.ChatCommands.Get("watch") != null)
                {
                    api.Logger.Warning("[ClaudeBot] /watch is taken by another command: no command for the overseer");
                    return;
                }
                cmd = api.ChatCommands.Create("watch");
            }
            else if (api.ChatCommands.Get("watch") == null) cmd.WithAlias("watch");     // an alias would replace a command of that name
            else api.Logger.Warning("[ClaudeBot] /watch is taken by another command: /смотритель only");
            cmd.WithDescription("Сообщение Смотрителю деревни (не боту): что случилось")
               .RequiresPrivilege(Privilege.chat)
               .WithArgs(parsers.OptionalAll("text"))
               .HandleWith(args =>
               {
                   var p = args.Caller.Player as IServerPlayer;
                   string text = args[0] as string;
                   string answer = Record(api, p != null ? p.PlayerName : "console", p != null ? p.PlayerUID : null,
                       p != null && p.Entity != null ? p.Entity.ServerPos.XYZ : null, text, "command");
                   return TextCommandResult.Success(Vtml(answer));
               });
        }

        static string Vtml(string s) => s.Replace("<", "&lt;").Replace(">", "&gt;");

        /// <summary>A text inside a log line: the logger formats it (braces).</summary>
        static string Braces(string s) => (s ?? "").Replace("{", "{{").Replace("}", "}}");
    }
}
