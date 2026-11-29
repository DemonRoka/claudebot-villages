using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Threading;

namespace ClaudeBot
{
    /// <summary>
    /// A folder of order files (claudebots/N/in, claudebots/in, claudebots/zones/requests), looked at only when something
    /// came into it (28.11, stage Г of the audit: each bot listed its folder five times a second on the main thread, ~0.1 ms
    /// a listing — half a second a minute with 100 residents, for folders empty nearly always). The system's watcher marks
    /// the folder; a look at it every few seconds all the same, in case a mark was lost (the watcher's buffer full, a
    /// network folder). Without a watcher (it could not start) the folder is looked at every time, as before.
    /// </summary>
    sealed class FolderWatch : IDisposable
    {
        const long LookEveryMs = 2000;

        readonly string dir, pattern;
        IDisposable watcher;        // a System.IO.FileSystemWatcher, by reflection: the game's compiler has no reference to its assembly
        volatile bool came = true;
        long nextLook;

        static Type watcherType;
        static bool watcherLooked;

        internal FolderWatch(string dir, string pattern = "*.json")
        {
            this.dir = dir;
            this.pattern = pattern;
            try
            {
                Directory.CreateDirectory(dir);
                if (!watcherLooked)
                {
                    watcherLooked = true;
                    watcherType = Type.GetType("System.IO.FileSystemWatcher, System.IO.FileSystem.Watcher", false);
                }
                if (watcherType == null) return;
                object w = Activator.CreateInstance(watcherType, dir);
                Type filters = watcherType.GetProperty("NotifyFilter").PropertyType;
                // FileName | LastWrite | Size
                watcherType.GetProperty("NotifyFilter").SetValue(w, Enum.ToObject(filters, 1 | 16 | 8));
                watcherType.GetProperty("IncludeSubdirectories").SetValue(w, false);
                watcherType.GetProperty("Filter").SetValue(w, pattern);
                MethodInfo mark = typeof(FolderWatch).GetMethod(nameof(Mark), BindingFlags.NonPublic | BindingFlags.Instance);
                foreach (string ev in new[] { "Created", "Changed", "Renamed", "Error" })
                {
                    EventInfo ei = watcherType.GetEvent(ev);
                    ei.AddEventHandler(w, Delegate.CreateDelegate(ei.EventHandlerType, this, mark));
                }
                watcherType.GetProperty("EnableRaisingEvents").SetValue(w, true);
                watcher = (IDisposable)w;
            }
            catch
            {
                watcher = null;
            }
        }

        void Mark(object sender, EventArgs e) => came = true;

        internal bool Watched => watcher != null;

        /// <summary>Whether to look at the folder now: something came, or the look of every few seconds is due.</summary>
        internal bool Due()
        {
            if (watcher == null) return true;
            long now = Environment.TickCount64;
            if (!came && now < nextLook) return false;
            came = false;           // before the listing: what comes while it lists is marked again
            nextLook = now + LookEveryMs;
            return true;
        }

        /// <summary>A file was left for later (still being written): the next tick looks again.</summary>
        internal void Again() => came = true;

        /// <summary>
        /// The order files there, oldest name first, each read and deleted — [path, text]; a file still being written is
        /// left for the next look. Empty when nothing is due or nothing is there.
        /// </summary>
        internal string[][] Take()
        {
            if (!Due()) return Empty;
            string[] files;
            try { files = Directory.GetFiles(dir, pattern); }
            catch { return Empty; }
            if (files.Length == 0) return Empty;
            Array.Sort(files, StringComparer.Ordinal);
            var got = new List<string[]>();
            foreach (string f in files)
            {
                try
                {
                    string text = File.ReadAllText(f);
                    File.Delete(f);
                    got.Add(new[] { f, text });
                }
                catch
                {
                    Again();        // still being written: the next tick
                }
            }
            return got.ToArray();
        }

        static readonly string[][] Empty = new string[0][];

        public void Dispose()
        {
            try { watcher?.Dispose(); } catch { }
            watcher = null;
        }
    }

    /// <summary>
    /// A switch of the admin's that is a file in claudebots/ (no-defense, player-defense, heed-monsters): whether it is
    /// there, looked at once every 2 s for all the residents together (28.11, stage Г: «no-defense» was looked for on the
    /// disk several times in every resident's tick of 50 ms — a third of the job ticks' time on «Проба»).
    /// </summary>
    static class FlagFiles
    {
        const long EveryMs = 2000;
        static readonly Dictionary<string, KeyValuePair<long, bool>> seen = new Dictionary<string, KeyValuePair<long, bool>>();

        internal static bool On(string name)
        {
            long now = Environment.TickCount64;
            KeyValuePair<long, bool> s;
            if (seen.TryGetValue(name, out s) && now - s.Key < EveryMs) return s.Value;
            bool on;
            try { on = File.Exists(Path.Combine(Vintagestory.API.Config.GamePaths.DataPath, "claudebots", name)); }
            catch { on = s.Value; }
            seen[name] = new KeyValuePair<long, bool>(now, on);
            return on;
        }
    }

    /// <summary>
    /// Files rewritten whole again and again (claudebots/N/state.json every second), written off the main thread (28.11,
    /// stage Г: the write and the rename were most of a state's 1.4 ms, a resident's every second). The main thread hands
    /// over the text; one thread writes the latest text of each file, through a .tmp and a rename as before. A text not
    /// written yet is replaced by a newer one: only the newest of each file matters.
    /// </summary>
    static class FileWriter
    {
        static readonly object gate = new object();
        static readonly Dictionary<string, string> waiting = new Dictionary<string, string>();
        static readonly Dictionary<string, int> fails = new Dictionary<string, int>();
        static readonly AutoResetEvent wake = new AutoResetEvent(false);
        static readonly object writing = new object();      // one writer at a time: the thread, a flush at shutdown, a write now
        static Thread thread;
        static Action<string> warn;

        /// <summary>The text to be the file's whole content: written soon, on the writer's thread; now: here and now (a reader
        /// acts on the answer at once).</summary>
        internal static void Put(string path, string text, Action<string> onWarning, bool now = false)
        {
            if (now)
            {
                lock (writing)
                {
                    lock (gate)
                    {
                        if (onWarning != null) warn = onWarning;
                        waiting.Remove(path);       // an older text waiting would undo this one
                    }
                    Write(path, text);
                }
                return;
            }
            lock (gate)
            {
                if (onWarning != null) warn = onWarning;
                waiting[path] = text;
                if (thread == null)
                {
                    try
                    {
                        thread = new Thread(Run) { IsBackground = true, Name = "ClaudeBot file writer" };
                        thread.Start();
                    }
                    catch
                    {
                        thread = null;
                        waiting.Remove(path);
                        lock (writing) Write(path, text);        // no thread: here, as before
                        return;
                    }
                }
            }
            wake.Set();
        }

        /// <summary>Writes what waits, here and now (the server stops).</summary>
        internal static void Flush()
        {
            // Taken and written under one lock: a text taken by one writer is on the disk before another takes a newer one.
            lock (writing)
            {
                KeyValuePair<string, string>[] all;
                lock (gate)
                {
                    all = new KeyValuePair<string, string>[waiting.Count];
                    int i = 0;
                    foreach (var kv in waiting) all[i++] = kv;
                    waiting.Clear();
                }
                foreach (var kv in all) Write(kv.Key, kv.Value);
            }
        }

        static void Run()
        {
            while (true)
            {
                try
                {
                    wake.WaitOne(2000);
                    Flush();
                }
                catch (ThreadInterruptedException) { return; }
                catch { }
            }
        }

        static void Write(string path, string text)
        {
            try
            {
                string tmp = path + ".tmp";
                File.WriteAllText(tmp, text);
                File.Move(tmp, path, true);
                lock (gate) fails.Remove(path);
            }
            catch (Exception e)
            {
                // Mostly a reader holding the file just then (Windows will not replace a file open for reading): the next
                // text writes it. Only a run of failures is worth a warning.
                int n;
                lock (gate)
                {
                    fails.TryGetValue(path, out n);
                    fails[path] = ++n;
                }
                if (n == 10) try { warn?.Invoke("no " + Path.GetFileName(path) + " written 10 times in a row: " + e.Message); } catch { }
            }
        }
    }
}
