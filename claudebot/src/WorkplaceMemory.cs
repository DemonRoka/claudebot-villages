using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace ClaudeBot
{
    // One ledger per server data directory, used only on the game thread. Runtime
    // leases die with the process; unfinished work survives and requires its owner.
    public sealed class WorkplaceMemory
    {
        sealed class Lease { public string Owner; public double Until; }
        readonly string path;
        readonly JObject root;
        readonly Dictionary<string, Lease> leases = new Dictionary<string, Lease>();
        public WorkplaceMemory(string path)
        {
            this.path = path;
            root = File.Exists(path) ? JObject.Parse(File.ReadAllText(path)) : new JObject();
            if (root["goals"] == null) root["goals"] = new JObject();
            if (!(root["goals"] is JObject)) throw new InvalidDataException("Invalid workplace memory");
            foreach (var bot in ((JObject)root["goals"]).Properties())
                foreach (var goal in ((JObject)bot.Value).Properties())
                    if ((string)goal.Value["phase"] == "working") goal.Value["phase"] = "interrupted";
        }
        public JObject Goal(int bot, string name) => root["goals"][bot.ToString()]?[name] as JObject;
        public static string Owner(int bot, string name) => bot + ":" + name;
        public static string Resource(JObject target)
        {
            if (target["entity"] != null) return "e:" + (long)target["entity"];
            var p = target["pos"] as JArray;
            return p == null ? null : "b:" + (int)Math.Floor((double)p[0]) + "," + (int)Math.Floor((double)p[1]) + "," + (int)Math.Floor((double)p[2]);
        }
        public static bool Pending(JObject goal) => goal != null && ((string)goal["phase"] == "working" || (string)goal["phase"] == "interrupted");
        public string Blocked(string resource, string owner, double now)
        {
            Lease lease;
            if (leases.TryGetValue(resource, out lease) && lease.Until > now && lease.Owner != owner) return lease.Owner;
            foreach (var bot in ((JObject)root["goals"]).Properties())
                foreach (var goal in ((JObject)bot.Value).Properties())
                {
                    string other = bot.Name + ":" + goal.Name;
                    if (other == owner || !Pending(goal.Value as JObject)) continue;
                    foreach (var r in (JArray)goal.Value["resources"]) if ((string)r == resource) return other;
                }
            return null;
        }
        public bool Acquire(List<string> resources, string owner, double now)
        {
            foreach (string r in resources) if (Blocked(r, owner, now) != null) return false;
            foreach (string r in resources) leases[r] = new Lease { Owner = owner, Until = now + 300 };
            return true;
        }
        public void Release(string owner)
        {
            var remove = new List<string>();
            foreach (var p in leases) if (p.Value.Owner == owner) remove.Add(p.Key);
            foreach (string r in remove) leases.Remove(r);
        }
        public void Record(int bot, string name, JObject definition, JObject targets, List<string> resources, string signature, string phase, double now)
        {
            var goals = (JObject)root["goals"];
            var mine = goals[bot.ToString()] as JObject;
            if (mine == null) goals[bot.ToString()] = mine = new JObject();
            if (mine[name] == null && mine.Count >= 64) throw new InvalidOperationException("64 workplace memories; forget an unused goal first");
            var row = new JObject { ["definition"] = definition.DeepClone(), ["targets"] = targets.DeepClone(),
                ["resources"] = new JArray(resources), ["signature"] = signature, ["phase"] = phase, ["updated"] = now };
            var previous = mine[name];
            mine[name] = row;
            try { Save(); }
            catch { if (previous == null) mine.Remove(name); else mine[name] = previous; throw; }
        }
        public void Phase(int bot, string name, string phase, double now)
        {
            JObject goal = Goal(bot, name);
            if (goal == null) return;
            string previous = (string)goal["phase"];
            goal["phase"] = phase; goal["updated"] = now;
            try { Save(); }
            catch { goal["phase"] = previous; throw; }
        }
        public void Forget(int bot, string name)
        {
            JObject goal = Goal(bot, name);
            if (Pending(goal)) throw new InvalidOperationException("release unfinished work before forgetting its target");
            var mine = root["goals"][bot.ToString()] as JObject;
            if (mine == null || goal == null) return;
            mine.Remove(name);
            try { Save(); } catch { mine[name] = goal; throw; }
        }
        void Save()
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string text = root.ToString(Formatting.None);
            // The panel reads this file now and then, and a replace in that moment is refused (15.10 00:13: Михаил's smith
            // crashed «Access to the path is denied» in its end, and the real outcome — the forge held a head — was lost).
            // A few tries; still refused — the ledger stays in memory and goes out whole with the next save.
            for (int i = 0; ; i++)
            {
                try
                {
                    File.WriteAllText(path + ".tmp", text);
                    File.Move(path + ".tmp", path, true);
                    return;
                }
                catch (Exception e)
                {
                    if (!(e is IOException) && !(e is UnauthorizedAccessException)) throw;
                    if (i >= 4) return;
                    System.Threading.Thread.Sleep(20);
                }
            }
        }
    }
}
