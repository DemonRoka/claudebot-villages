using System;
using System.Collections.Generic;

namespace ClaudeBot
{
    /// <summary>
    /// What the manager remembers about each speaker's general-chat lines for a few minutes (BotManager.Addressees);
    /// no game types, so operations/chat-memory/ checks it alone. T is the bot.
    ///  - Partner: the bot(s) the speaker last called BY NAME; a line without a name within WindowMs of that is for them
    ///    (the window slides with every such line, Touch, up to CapMs after the naming, so a long talk re-anchors on the next name).
    ///  - NoName / TakeNoName: the bots the speaker's last line WITHOUT a name reached; the next line that calls somebody
    ///    else gives them that line too (once), so they can drop what they took («я к Гостомыслу обращался»).
    /// Times are the world's milliseconds.
    /// </summary>
    internal sealed class ChatMemory<T> where T : class
    {
        public const long WindowMs = 180000;        // the partner holds this long after the last line to them
        public const long CapMs = 360000;           // ...but never longer than this after the last line that NAMED them

        sealed class Entry
        {
            public long Anchor, Last;
            public T[] Bots;
        }

        readonly Dictionary<string, Entry> named = new Dictionary<string, Entry>();
        readonly Dictionary<string, KeyValuePair<long, T[]>> noName = new Dictionary<string, KeyValuePair<long, T[]>>();

        /// <summary>The bots the speaker called by name, while the window holds (WindowMs since the last line to them, CapMs
        /// since the last naming), or null.</summary>
        public T[] Partner(string speaker, long now)
        {
            Entry p;
            return named.TryGetValue(speaker, out p) && now - p.Last < WindowMs && now - p.Anchor < CapMs ? p.Bots : null;
        }

        public void Named(string speaker, long now, T[] bots)
        {
            named[speaker] = new Entry { Anchor = now, Last = now, Bots = bots };
        }

        /// <summary>A nameless line went to the partner: the window starts anew (not past the cap).</summary>
        public void Touch(string speaker, long now)
        {
            Entry p;
            if (named.TryGetValue(speaker, out p)) p.Last = now;
        }

        /// <summary>The speaker turned to somebody else (a bot's own tab, a call to everyone): no partner in the general chat.</summary>
        public void Forget(string speaker)
        {
            named.Remove(speaker);
        }

        public void NoName(string speaker, long now, T[] bots)
        {
            noName[speaker] = new KeyValuePair<long, T[]>(now, bots);
        }

        /// <summary>The bots the speaker's last nameless line reached, if within WindowMs; it is forgotten either way.</summary>
        public T[] TakeNoName(string speaker, long now)
        {
            KeyValuePair<long, T[]> p;
            if (!noName.TryGetValue(speaker, out p)) return null;
            noName.Remove(speaker);
            return now - p.Key < WindowMs ? p.Value : null;
        }
    }

    internal static class ChatWords
    {
        /// <summary>A line open to anyone: a question that asks «кто», «кому», «у кого»… («Кто нарубит дров?») — not the partner's.</summary>
        public static bool IsOpenQuestion(string text)
        {
            string t = (text ?? "").TrimEnd(' ', '\t', '"', '\'', '»', ')');
            if (!t.EndsWith("?")) return false;
            foreach (string w in t.ToLowerInvariant().Replace('ё', 'е').Split(new[] { ' ', ',', '.', '!', '?', '-', ':', ';', '"', '«', '»', '(', ')', '\t' }, StringSplitOptions.RemoveEmptyEntries))
                if (w == "кто" || w == "кому" || w == "кого" || w == "кем" || w == "чей" || w == "чья" || w == "чье") return true;
            return false;
        }
    }
}
