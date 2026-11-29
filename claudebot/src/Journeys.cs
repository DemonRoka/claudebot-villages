using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        sealed class JourneyEdge
        {
            public int A, B;
            public string Name;
            public bool Recorded;
        }

        static Vec3d JourneyPoint(JToken token)
        {
            var a = token as JArray;
            if (a == null || a.Count != 3) throw new TaskFail("network point must be [x,y,z]", "blocked");
            var values = new double[3];
            for (int i = 0; i < 3; i++)
            {
                if (a[i].Type != JTokenType.Float && a[i].Type != JTokenType.Integer)
                    throw new TaskFail("network coordinates must be numbers", "blocked");
                values[i] = (double)a[i];
                if (double.IsNaN(values[i]) || double.IsInfinity(values[i]) || Math.Abs(values[i]) > 30000000)
                    throw new TaskFail("invalid network coordinate", "blocked");
            }
            return new Vec3d(values[0], values[1], values[2]);
        }

        List<JourneyEdge> JourneyPlan(List<Vec3d> nodes, List<JourneyEdge> edges, int goal, HashSet<string> excluded, HashSet<int> noEntry)
        {
            int count = nodes.Count;
            var cost = new double[count]; var used = new bool[count]; var previous = new JourneyEdge[count];
            Vec3d here = bot.ServerPos.XYZ;
            var memory = FailedLinks();
            for (int i = 0; i < count; i++)
            {
                double d = here.DistanceTo(nodes[i]);
                string key = LinkKey(here, nodes[i]);
                cost[i] = i != goal && !noEntry.Contains(i) && d <= 40 && !excluded.Contains(key) && memory[key] == null ? d * 3 + 4 : double.PositiveInfinity;
                if (!double.IsPositiveInfinity(cost[i])) previous[i] = new JourneyEdge { A = -1, B = i, Name = "entry" };
            }
            for (int step = 0; step < count; step++)
            {
                int a = -1;
                for (int i = 0; i < count; i++) if (!used[i] && !double.IsPositiveInfinity(cost[i]) && (a < 0 || cost[i] < cost[a])) a = i;
                if (a < 0) return null;
                if (a == goal) break;
                used[a] = true;
                foreach (var e in edges)
                {
                    if (e.A != a || used[e.B]) continue;
                    string key = LinkKey(nodes[e.A], nodes[e.B]);
                    if (excluded.Contains(key) || memory[key] != null) continue;
                    double next = cost[a] + nodes[a].DistanceTo(nodes[e.B]) + (e.Recorded ? 0 : 2);
                    if (next < cost[e.B]) { cost[e.B] = next; previous[e.B] = e; }
                }
            }
            if (previous[goal] == null) return null;
            var result = new List<JourneyEdge>();
            for (int at = goal; at >= 0; )
            {
                var e = previous[at];
                if (e == null || result.Count > count) return null;
                result.Add(e); at = e.A;
            }
            result.Reverse();
            return result;
        }

        IEnumerable<object> JourneySkill(JObject network, double near)
        {
            var rawNodes = network["nodes"] as JArray; var rawEdges = network["edges"] as JArray;
            if ((int?)network["version"] != 1 || rawNodes == null || rawNodes.Count < 2 || rawNodes.Count > 512
                || rawEdges == null || rawEdges.Count > 4096 || near < .2 || near > 3 || double.IsNaN(near))
                throw new TaskFail("invalid or oversized navigation network", "blocked");
            int goal = (int?)network["goal"] ?? -1;
            if (goal < 0 || goal >= rawNodes.Count) throw new TaskFail("invalid network goal", "blocked");
            var nodes = new List<Vec3d>(); var edges = new List<JourneyEdge>();
            foreach (var t in rawNodes) nodes.Add(JourneyPoint(t));
            foreach (var t in rawEdges)
            {
                if (!(t is JObject)) throw new TaskFail("invalid network edge", "blocked");
                int a = (int?)t["a"] ?? -1, b = (int?)t["b"] ?? -1;
                if (a < 0 || b < 0 || a >= nodes.Count || b >= nodes.Count || a == b || nodes[a].DistanceTo(nodes[b]) > 20.01)
                    throw new TaskFail("invalid or discontinuous network edge", "blocked");
                edges.Add(new JourneyEdge { A = a, B = b, Name = Clip((string)t["name"] ?? "route", 80), Recorded = (bool?)t["recorded"] ?? false });
            }
            var excluded = new HashSet<string>();
            var noEntry = new HashSet<int>();
            double deadline = Seconds + 180;
            int failures = 0, walked = 0;
            RecoveryNote("network", "planning from actual position; active failed links: " + FailedLinks().Count);
            while (bot.ServerPos.DistanceTo(nodes[goal]) > near || Math.Abs(bot.ServerPos.Y - nodes[goal].Y) > 1.2)
            {
                if (Seconds >= deadline || walked >= 512 || failures >= 8)
                    throw new TaskFail("no path: navigation recovery budget exhausted; " + failures + " failed legs, " + walked + " completed", "no_path");
                var plan = JourneyPlan(nodes, edges, goal, excluded, noEntry);
                if (plan == null) throw new TaskFail("no path through known routes; failed links cooling down for up to 120 seconds", "no_path");
                bool replan = false;
                foreach (var edge in plan)
                {
                    Vec3d target = nodes[edge.B], before = bot.ServerPos.XYZ.Clone();
                    string key = LinkKey(edge.A < 0 ? before : nodes[edge.A], target);
                    double tolerance = edge.B == goal ? near : .9;
                    TaskFail failure = null;
                    Progress("route " + edge.Name + ": " + P(target) + (failures > 0 ? "; alternative after " + failures + " failed legs" : ""));
                    var pointPath = new JArray();
                    pointPath.Add(new JArray(target.X, target.Y, target.Z));
                    Func<IEnumerable<object>> move = () => edge.Recorded
                        ? RouteSkill(pointPath, tolerance, true)
                        : WalkTo(target, tolerance, 35);
                    using (var it = RecoverMovement(move, edge.Name).GetEnumerator())
                    {
                        while (true)
                        {
                            if (Seconds >= deadline) throw new TaskFail("no path: navigation time budget exhausted", "no_path");
                            bool more;
                            try { more = it.MoveNext(); }
                            catch (TaskFail f) { failure = f; break; }
                            if (!more) break;
                            yield return it.Current;
                        }
                    }
                    if (failure == null && (bot.ServerPos.DistanceTo(target) > tolerance + .25 || Math.Abs(bot.ServerPos.Y - target.Y) > 1.2))
                        failure = new TaskFail("no path: leg ended without reaching its checkpoint", "no_path");
                    if (failure != null)
                    {
                        string reason = failure.Reason ?? FailReason(failure.Message);
                        RecoveryNote("exclude", edge.Name + " " + key + ": " + failure.Message, reason);
                        if (reason == "hazard" || reason == "no_item" || reason == "other") throw new TaskFail(failure.Message, reason);
                        excluded.Add(key); RememberLink(key, reason);
                        noEntry.Add(edge.B);
                        // Also block this attempted connector from the new physical position.
                        excluded.Add(LinkKey(bot.ServerPos.XYZ, target));
                        failures++; replan = true;
                        yield return .25;
                        break;
                    }
                    walked++;
                    RecoveryNote("reached", edge.Name + " " + P(target));
                    if (walked >= 512) break;
                }
                if (!replan && bot.ServerPos.DistanceTo(nodes[goal]) <= near + .25 && Math.Abs(bot.ServerPos.Y - nodes[goal].Y) <= 1.2) break;
            }
            job.Status = "arrived at " + P(bot.ServerPos.XYZ) + " by known routes; " + walked + " verified legs, " + failures + " replans";
        }
    }
}
