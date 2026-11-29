using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Looking for a place to build, as a settler walks the land: level, dry, open ground of w by d with room above it,
    /// not farmland, a path, a building or someone's claim. site [w=5] [d=5] [h=4] [x= z= | pos= | player=] [r=24] [n=3]:
    /// the best few plots, the levellest first, then the nearest; each with its north-west corner at floor level (the
    /// first air layer above the ground, as house.py takes it) and how many cells would need digging or filling.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        class Plot
        {
            public int X, Z, Floor, Work, Low, High;
            public double Dist, Score;
            public string Ground;
        }

        IEnumerable<object> SiteSkill(JObject o)
        {
            int w = Math.Max(3, Math.Min(16, (int?)o["w"] ?? 5)), d = Math.Max(3, Math.Min(16, (int?)o["d"] ?? 5));
            int h = Math.Max(2, Math.Min(8, (int?)o["h"] ?? 4));
            int r = Math.Max(4, Math.Min(48, (int?)o["r"] ?? 24)), most = Math.Max(1, Math.Min(8, (int?)o["n"] ?? 3));
            Vec3d c = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            string forPlayer = ForPlayer(o);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cx = (int)Math.Floor(c.X), cz = (int)Math.Floor(c.Z), size = 2 * r + 1;
            var gy = new int[size, size];
            var ok = new bool[size, size];
            var kind = new char[size, size];
            var probe = new BlockPos(0, 0, 0, 0);
            Progress("looking over the land within " + r + " m for " + w + " by " + d);
            for (int i = 0; i < size; i++)
            {
                for (int j = 0; j < size; j++)
                {
                    int x = cx - r + i, z = cz - r + j;
                    int g;
                    char k = Classify(x, z, out g);
                    kind[i, j] = k;
                    gy[i, j] = g;
                    if (g <= 0 || "sg#,:'".IndexOf(k) < 0) continue;
                    bool clear = true;
                    for (int y = g + 1; y <= g + h && clear; y++)
                    {
                        probe.Set(x, y, z);
                        Block above = ba.GetBlock(probe);
                        Cuboidf[] boxes = above.GetCollisionBoxes(ba, probe);
                        // Snow on the ground (a layer has a box of 1/8 to 1/4 block) and snowed-over grass: what a build sets its
                        // blocks in place of (replaceable), no obstacle. In winter every place was «not open» (15.10).
                        if (boxes != null && boxes.Length > 0 && above.Replaceable < 6000) clear = false;
                        else if (ba.GetBlock(probe, BlockLayersAccess.Fluid).Id != 0) clear = false;
                    }
                    if (!clear) continue;
                    probe.Set(x, g, z);
                    if (WorkBlocked(probe, forPlayer) != null) continue;
                    ok[i, j] = true;
                }
                if (i % 8 == 7) yield return null;
            }
            var plots = new List<Plot>();
            for (int i = 0; i + w <= size; i++)
            {
                for (int j = 0; j + d <= size; j++)
                {
                    bool good = true;
                    int lo = int.MaxValue, hi = int.MinValue;
                    var count = new Dictionary<int, int>();
                    int grass = 0;
                    for (int a = 0; a < w && good; a++)
                    {
                        for (int b = 0; b < d; b++)
                        {
                            if (!ok[i + a, j + b]) { good = false; break; }
                            int g = gy[i + a, j + b];
                            lo = Math.Min(lo, g);
                            hi = Math.Max(hi, g);
                            int n0;
                            count.TryGetValue(g, out n0);
                            count[g] = n0 + 1;
                            if (kind[i + a, j + b] == 'g') grass++;
                        }
                    }
                    if (!good || hi - lo > 1) continue;
                    int floorG = lo, best = -1;
                    foreach (var kv in count) if (kv.Value > best) { best = kv.Value; floorG = kv.Key; }
                    int work = w * d - best;
                    double px = cx - r + i + w / 2.0, pz = cz - r + j + d / 2.0;
                    double dist = Math.Sqrt(Sq(px - c.X) + Sq(pz - c.Z));
                    plots.Add(new Plot
                    {
                        X = cx - r + i, Z = cz - r + j, Floor = floorG + 1, Work = work, Low = lo, High = hi, Dist = dist,
                        Score = work * 3 + dist * 0.3, Ground = grass > w * d / 2 ? "grass" : "bare"
                    });
                }
                if (i % 16 == 15) yield return null;
            }
            plots.Sort((a, b) => a.Score.CompareTo(b.Score));
            var picked = new List<Plot>();
            foreach (Plot p in plots)
            {
                bool overlaps = false;
                foreach (Plot q in picked)
                {
                    if (p.X < q.X + w && q.X < p.X + w && p.Z < q.Z + d && q.Z < p.Z + d) { overlaps = true; break; }
                }
                if (overlaps) continue;
                picked.Add(p);
                if (picked.Count >= most) break;
            }
            if (picked.Count == 0) throw new TaskFail("no level, open " + w + " by " + d + " within " + r + " m of " + P(c) + " (try a smaller size or another place)");
            var sb = new StringBuilder();
            foreach (Plot p in picked)
            {
                sb.Append(sb.Length > 0 ? "; " : "").Append(w).Append('x').Append(d).Append(" at ").Append(p.X).Append(',').Append(p.Floor).Append(',').Append(p.Z)
                  .Append(" (north-west corner, floor level), ")
                  .Append(p.Work == 0 ? "level" : p.Work + " cells to " + (p.High >= p.Floor ? "dig" : "fill") + " (ground " + p.Low + ".." + p.High + ")")
                  .Append(", ").Append(p.Ground).Append(", ").Append(N(p.Dist)).Append(" m away");
            }
            job.Status = sb.ToString();
        }
    }
}
