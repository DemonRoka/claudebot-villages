using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Reflection;
using System.Text;
using System.Threading;
using Vintagestory.API.Config;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>
    /// Who holds the server's main thread (24.11 «Тест-100»: single ticks of 50–120 s, the game's profiler saying only
    /// «gmleClaudeBot.BotManager»). Each of the manager's listeners marks what runs (the listener, the bot, the part of
    /// its tick); a watcher thread logs a mark held longer than WatchSeconds — the bot, its job, its last progress and the
    /// job's chain of coroutines as they stand (read by reflection off the compiler's state machines) — and again every
    /// further WatchEvery seconds while it lasts; the main thread logs a bot's tick slower than SlowMs when it ends.
    /// Searches bump Count as they look over places: a count that grows between two lines of the watcher is a search
    /// still going.
    /// </summary>
    static class TickWatch
    {
        const double WatchSeconds = 5, WatchEvery = 15, SlowMs = 400;

        static ICoreServerAPI sapi;
        static Thread watcher;
        static readonly Stopwatch clock = Stopwatch.StartNew();

        // Written by the main thread, read by the watcher (references and ints: torn reads impossible, stale ones harmless).
        static volatile string listener;
        static volatile ClaudeBotSystem botNow;
        static volatile string part;
        static volatile string where;
        static long markSeq, markAt;            // Interlocked
        internal static int Count;              // places looked over by the search running now (not exact: only grows)

        internal static void Start(ICoreServerAPI api)
        {
            sapi = api;
            if (watcher != null) return;
            try
            {
                watcher = new Thread(Watch) { IsBackground = true, Name = "ClaudeBot tick watch", Priority = ThreadPriority.AboveNormal };
                watcher.Start();
            }
            catch (Exception e)
            {
                api.Logger.Warning("[ClaudeBot] tick watch not started: " + e.Message);
            }
        }

        // ---- the main thread's time by part, summed (28.11, stage Г of the audit: the body's ticks measured before and
        // after making them cheaper). Each listener's time and each part's within it, the calls and the longest one; every
        // minute one line of it into claudebots/tickwatch.jsonl (ms in that minute). Main thread only.

        sealed class Acc { internal long Ticks, Calls, Max; }

        static readonly Dictionary<string, Acc> listeners = new Dictionary<string, Acc>();
        static readonly Dictionary<string, Dictionary<string, Acc>> parts = new Dictionary<string, Dictionary<string, Acc>>();
        static readonly Dictionary<string, Acc> others = new Dictionary<string, Acc>();
        static Acc listenerAcc, partAcc;
        static Dictionary<string, Acc> listenerParts;
        static long listenerAt, partAt, sumsFrom = -1;
        static long serverTicks, lateTicks;
        static float worstDt;
        /// <summary>The bots in the manager's list now (for the minute's line).</summary>
        internal static int Bots;

        static Acc Get(Dictionary<string, Acc> d, string key)
        {
            Acc a;
            if (!d.TryGetValue(key, out a)) d[key] = a = new Acc();
            return a;
        }

        static void Add(Acc a, long ticks)
        {
            a.Ticks += ticks;
            a.Calls++;
            if (ticks > a.Max) a.Max = ticks;
        }

        static void ClosePart(long now)
        {
            if (partAcc != null) Add(partAcc, now - partAt);
            partAcc = null;
        }

        static void OpenPart(string what, long now)
        {
            if (listenerParts == null) return;
            partAcc = Get(listenerParts, what ?? "-");
            partAt = now;
        }

        /// <summary>A tick of the server (the every-tick listener's dt): their count and the late ones, for the minute's line.</summary>
        internal static void ServerTick(float dt)
        {
            serverTicks++;
            if (dt > 0.2f) lateTicks++;
            if (dt > worstDt) worstDt = dt;
        }

        /// <summary>The clock now, for Took.</summary>
        internal static long Mark() => clock.ElapsedTicks;

        /// <summary>A listener outside the manager's (AdminLink, ZoneSurvey, Terrain …) took the time since its Mark.</summary>
        internal static void Took(string what, long since)
        {
            long now = clock.ElapsedTicks;
            Add(Get(others, what), now - since);
            MaybeWriteSums(now);
        }

        /// <summary>A listener outside the manager's, its time summed under that name.</summary>
        internal static Action<float> Watched(string what, Action<float> tick) => dt =>
        {
            long t = Mark();
            try { tick(dt); }
            finally { Took(what, t); }
        };

        static string N(double v, int digits) => Math.Round(v, digits).ToString(System.Globalization.CultureInfo.InvariantCulture);

        static double Ms(long ticks) => Math.Round(ticks * 1000.0 / Stopwatch.Frequency, 2);

        static void MaybeWriteSums(long now)
        {
            if (sumsFrom < 0) { sumsFrom = now; return; }
            double s = (now - sumsFrom) / (double)Stopwatch.Frequency;
            if (s < 60) return;
            try
            {
                var sb = new StringBuilder();
                sb.Append("{\"t\":").Append(N(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0, 1))
                  .Append(",\"s\":").Append(N(s, 1)).Append(",\"bots\":").Append(Bots)
                  .Append(",\"ticks\":").Append(serverTicks).Append(",\"late\":").Append(lateTicks)
                  .Append(",\"worstDt\":").Append(N(worstDt, 3)).Append(",\"parts\":{");
                bool first = true;
                void One(string key, Acc a)
                {
                    if (!first) sb.Append(',');
                    first = false;
                    sb.Append('"').Append(key.Replace("\"", "'")).Append("\":[").Append(N(Ms(a.Ticks), 2)).Append(',').Append(a.Calls)
                      .Append(',').Append(N(Ms(a.Max), 2)).Append(']');
                }
                foreach (KeyValuePair<string, Acc> l in listeners)
                {
                    One(l.Key, l.Value);
                    Dictionary<string, Acc> ps;
                    if (parts.TryGetValue(l.Key, out ps)) foreach (KeyValuePair<string, Acc> p in ps) One(l.Key + "/" + p.Key, p.Value);
                }
                foreach (KeyValuePair<string, Acc> o in others) One(o.Key, o.Value);
                sb.Append("}}\n");
                string path = System.IO.Path.Combine(GamePaths.DataPath, "claudebots", "tickwatch.jsonl");
                var fi = new System.IO.FileInfo(path);
                if (fi.Exists && fi.Length > 2000000) System.IO.File.Delete(path + ".old");
                if (fi.Exists && fi.Length > 2000000) System.IO.File.Move(path, path + ".old");
                System.IO.File.AppendAllText(path, sb.ToString());
            }
            catch (Exception e)
            {
                try { sapi?.Logger.Warning("[ClaudeBot] tick watch sums: " + e.Message); } catch { }
            }
            listeners.Clear();
            parts.Clear();
            others.Clear();
            serverTicks = lateTicks = 0;
            worstDt = 0;
            sumsFrom = now;
        }

        /// <summary>A listener of the manager begins (its bot not yet known).</summary>
        internal static void Begin(string what)
        {
            long now = clock.ElapsedTicks;
            listenerAcc = Get(listeners, what);
            if (!parts.TryGetValue(what, out listenerParts)) parts[what] = listenerParts = new Dictionary<string, Acc>();
            listenerAt = now;
            OpenPart("-", now);
            listener = what;
            botNow = null;
            part = null;
            where = null;
            Interlocked.Exchange(ref markAt, clock.ElapsedTicks);
            Interlocked.Increment(ref markSeq);
        }

        /// <summary>A bot's turn in the listener; the time its tick started (for Done).</summary>
        internal static long Bot(ClaudeBotSystem b)
        {
            botNow = b;
            part = null;
            where = null;
            Count = 0;
            long t = clock.ElapsedTicks;
            ClosePart(t);
            OpenPart("-", t);
            Interlocked.Exchange(ref markAt, t);
            Interlocked.Increment(ref markSeq);
            return t;
        }

        /// <summary>The part of a bot's tick that runs now ("job", "idle", "senses" …).</summary>
        internal static void Part(string what)
        {
            part = what;
            long now = clock.ElapsedTicks;
            ClosePart(now);
            OpenPart(what, now);
        }

        /// <summary>A search begins its loop (named for the log).</summary>
        internal static void Where(string what)
        {
            where = what;
            Count = 0;
        }

        /// <summary>The bot's tick ended: logged when it was slow.</summary>
        internal static void Done(ClaudeBotSystem b, long started)
        {
            double ms = (clock.ElapsedTicks - started) * 1000.0 / Stopwatch.Frequency;
            if (ms < SlowMs) return;
            try { sapi?.Logger.Warning("[ClaudeBot] slow tick: " + Words(listener, b, part, where, ms / 1000)); }
            catch { }
        }

        /// <summary>The listener ended.</summary>
        internal static void End()
        {
            long now = clock.ElapsedTicks;
            ClosePart(now);
            if (listenerAcc != null) Add(listenerAcc, now - listenerAt);
            listenerAcc = null;
            listenerParts = null;
            MaybeWriteSums(now);
            botNow = null;
            listener = null;
            Interlocked.Increment(ref markSeq);
        }

        static void Watch()
        {
            long seenSeq = -1;
            double nextSay = WatchSeconds;
            while (true)
            {
                try
                {
                    Thread.Sleep(1000);
                    long seq = Interlocked.Read(ref markSeq);
                    string l = listener;
                    if (l == null)
                    {
                        seenSeq = -1;
                        continue;
                    }
                    if (seq != seenSeq)
                    {
                        seenSeq = seq;
                        nextSay = WatchSeconds;
                        continue;
                    }
                    double held = (clock.ElapsedTicks - Interlocked.Read(ref markAt)) / (double)Stopwatch.Frequency;
                    if (held < nextSay) continue;
                    nextSay = held + WatchEvery;
                    sapi?.Logger.Warning("[ClaudeBot] tick watch: the main thread held " + Words(l, botNow, part, where, held));
                }
                catch (ThreadInterruptedException) { return; }
                catch (Exception e)
                {
                    try { sapi?.Logger.Warning("[ClaudeBot] tick watch: " + e.Message); } catch { }
                }
            }
        }

        static string Words(string l, ClaudeBotSystem b, string p, string w, double seconds)
        {
            var sb = new StringBuilder();
            sb.Append(Math.Round(seconds, 1)).Append(" s in ").Append(l ?? "?");
            if (b != null)
            {
                sb.Append(", bot ").Append(b.Def?.Id).Append(' ').Append(b.Name);
                if (p != null) sb.Append(", part ").Append(p);
                if (w != null) sb.Append(", search ").Append(w).Append(" (").Append(Count).Append(" places)");
                BotJob j = b.JobNow;
                if (j != null)
                {
                    sb.Append(", job ").Append(j.Verb).Append(' ').Append(j.Id);
                    sb.Append(", coroutines: ").Append(Chain(j.Steps));
                    string st = j.Status ?? "";
                    if (st.Length > 160) st = st.Substring(0, 160) + "…";
                    sb.Append(", last progress: ").Append(st);
                }
                else if (p != null) sb.Append(", no job");
            }
            return sb.ToString();
        }

        /// <summary>The coroutines a job stands in, outer to inner: each state machine's method and state, the inner one
        /// found in its fields (a foreach's enumerator, a hoisted local enumerator).</summary>
        internal static string Chain(object e)
        {
            var sb = new StringBuilder();
            var seen = new HashSet<object>();
            for (int depth = 0; e != null && depth < 30 && seen.Add(e); depth++)
            {
                Type t = e.GetType();
                if (sb.Length > 0) sb.Append(" > ");
                sb.Append(MethodOf(t.Name));
                object inner = null;
                int state = int.MinValue;
                foreach (FieldInfo f in t.GetFields(BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public))
                {
                    if (f.Name == "<>1__state" && f.FieldType == typeof(int)) state = (int)f.GetValue(e);
                    if (!typeof(IEnumerator).IsAssignableFrom(f.FieldType) && f.FieldType != typeof(object)) continue;
                    object v = f.GetValue(e);
                    if (v == null || !(v is IEnumerator) || !v.GetType().Name.Contains("d__")) continue;
                    // the foreach's enumerator first (<>7__wrap…), else a hoisted local one
                    if (inner == null || f.Name.StartsWith("<>7__wrap")) inner = v;
                }
                if (state != int.MinValue) sb.Append('[').Append(state).Append(']');
                e = inner;
            }
            return sb.ToString();
        }

        static string MethodOf(string typeName)
        {
            int a = typeName.IndexOf('<'), b = typeName.IndexOf('>');
            return a >= 0 && b > a ? typeName.Substring(a + 1, b - a - 1) : typeName;
        }
    }
}
