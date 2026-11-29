using System;
using System.Collections.Generic;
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
    /// Terrain for the master plan (14.10: «генплан … в уголке админа 3D-вид, который позволит летать прямо по
    /// серверу и наблюдать будущую постройку в реальной среде карты»). On the panel's request — the file
    /// claudebots/terrain/ask.json: chunk columns, how deep under the ground and how high over it — each column is looked at
    /// block by block, a few layers a tick, and written to claudebots/terrain/c_&lt;cx&gt;_&lt;cz&gt;.json: a palette of block codes
    /// and runs of palette indices (y, then z, then x), the fluid layer the same way, the rain height map. The world
    /// generator's structures round the columns (ruins, translocator rooms…) go to claudebots/terrain/structures.json.
    /// Nothing in the world changes; a column not loaded is asked for and looked at once it has come in.
    /// </summary>
    public class TerrainSnapshots : ModSystem
    {
        const double BudgetMs = 12;         // block reading per tick (the tick is every 100 ms)
        const int MaxHeight = 192;          // layers of one column at most
        const int Loading = 4;              // columns asked to load at one time (loading is the server's own heavy work)
        const double LoadWait = 90;         // seconds a column asked for may take to come in before it is given up

        class Job
        {
            public int Cx, Cz, Down = 16, Up = 24, YMin = int.MinValue, YMax = int.MinValue;
            public double NotBefore, AskedAt;
            public bool Started;
            public int Y0, Y1, Y;
            public ushort[] Rain;
            public Dictionary<string, int> Pal, FPal;
            public List<string> PalList, FPalList;
            public List<int> Runs, FRuns;
            public int Last = -1, Count, FLast = -1, FCount;
        }

        ICoreServerAPI sapi;
        string dir, askPath, statePath, structPath;
        readonly List<Job> queue = new List<Job>();
        readonly Dictionary<string, double> doneAt = new Dictionary<string, double>();
        readonly Dictionary<string, JArray> structures = new Dictionary<string, JArray>();    // per map region "rx,rz"
        readonly Dictionary<int, string> codeOf = new Dictionary<int, string>();
        int done;
        string lastError;
        double stateAt;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            dir = Path.Combine(GamePaths.DataPath, "claudebots", "terrain");
            askPath = Path.Combine(dir, "ask.json");
            statePath = Path.Combine(dir, "state.json");
            structPath = Path.Combine(dir, "structures.json");
            try
            {
                if (File.Exists(structPath) && JObject.Parse(File.ReadAllText(structPath))["regions"] is JObject regs)
                    foreach (var kv in regs)
                        if (kv.Value is JArray a) structures[kv.Key] = a;
            }
            catch (Exception) { }
            api.Event.RegisterGameTickListener(TickWatch.Watched("terrain", Tick), 100);
        }

        static double Now() => DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;

        void Tick(float dt)
        {
            try
            {
                TakeAsk();
                Work();
            }
            catch (Exception e)
            {
                lastError = e.Message;
                sapi.Logger.Warning("[ClaudeBot] terrain: " + e.Message);
                if (queue.Count > 0) queue.RemoveAt(0);
            }
            if (Now() - stateAt > 1) WriteState();
        }

        /// <summary>The panel's request: {"cols":[[cx,cz],…], "down":16, "up":24, "ymin":…, "ymax":…, "force":false}.</summary>
        FolderWatch askIn;      // the folder looked at when something came into it (FolderWatch.cs; 28.11 stage Г)

        void TakeAsk()
        {
            if (askIn == null) askIn = new FolderWatch(dir, "ask.json");
            if (!askIn.Due() || !File.Exists(askPath)) return;
            JObject ask;
            try
            {
                ask = JObject.Parse(File.ReadAllText(askPath));
                File.Delete(askPath);
            }
            catch (Exception e)
            {
                lastError = "ask: " + e.Message;
                try { File.Delete(askPath); } catch (Exception) { }
                return;
            }
            bool force = (bool?)ask["force"] ?? false;
            int down = Math.Max(0, Math.Min(128, (int?)ask["down"] ?? 16)), up = Math.Max(0, Math.Min(96, (int?)ask["up"] ?? 24));
            int ymin = (int?)ask["ymin"] ?? int.MinValue, ymax = (int?)ask["ymax"] ?? int.MinValue;
            if (!(ask["cols"] is JArray cols)) return;
            foreach (JToken t in cols)
            {
                if (!(t is JArray c) || c.Count < 2) continue;
                int cx = (int)c[0], cz = (int)c[1];
                // [cx, cz, ymin]: this column down to ymin (a tunnel under it), the others as asked.
                int cymin = c.Count >= 3 && c[2].Type == JTokenType.Integer ? (int)c[2] : ymin;
                string key = cx + "," + cz;
                if (!force && doneAt.TryGetValue(key, out double at) && Now() - at < 30) continue;
                Job have = queue.Find(j => j.Cx == cx && j.Cz == cz);
                if (have != null)
                {
                    if (!have.Started)
                    {
                        have.Down = Math.Max(have.Down, down);
                        have.Up = Math.Max(have.Up, up);
                        if (cymin != int.MinValue) have.YMin = have.YMin == int.MinValue ? cymin : Math.Min(have.YMin, cymin);
                    }
                    continue;
                }
                if (queue.Count >= 4096) break;
                queue.Add(new Job { Cx = cx, Cz = cz, Down = down, Up = up, YMin = cymin, YMax = ymax });
            }
        }

        void Work()
        {
            double t0 = Now();
            int guard = 0;
            // Columns asked to load and not in yet: a few at a time (14.10 live: 117 columns asked at once gave 19 ticks of
            // 0.8–1 s while the server loaded them, and the far ones ran out of waiting).
            int asked = 0;
            foreach (Job q in queue) if (q.AskedAt > 0 && !q.Started) asked++;
            while (queue.Count > 0 && (Now() - t0) * 1000 < BudgetMs && guard++ < 64)
            {
                Job j = queue[0];
                if (!j.Started)
                {
                    if (j.NotBefore > Now())
                    {
                        // Waiting for its column to load: the next one meanwhile (round the queue, not a busy wait).
                        queue.RemoveAt(0);
                        queue.Add(j);
                        if (queue.TrueForAll(q => !q.Started && q.NotBefore > Now())) return;
                        continue;
                    }
                    if (!Begin(j))
                    {
                        queue.RemoveAt(0);
                        if (j.AskedAt <= 0)
                        {
                            if (asked < Loading)
                            {
                                sapi.WorldManager.LoadChunkColumnPriority(j.Cx, j.Cz);
                                j.AskedAt = Now();
                                asked++;
                            }
                        }
                        else if (Now() - j.AskedAt > LoadWait)
                        {
                            lastError = "column " + j.Cx + "," + j.Cz + " did not load";
                            asked--;
                            continue;
                        }
                        j.NotBefore = Now() + 1;
                        queue.Add(j);
                        continue;
                    }
                    if (j.AskedAt > 0) asked--;
                }
                if (Layers(j, t0))
                {
                    Finish(j);
                    queue.RemoveAt(0);
                }
            }
        }

        /// <summary>The column's height range from its rain map; false while it is not loaded.</summary>
        bool Begin(Job j)
        {
            IMapChunk mc = sapi.WorldManager.GetMapChunk(j.Cx, j.Cz);
            if (mc == null || mc.RainHeightMap == null) return false;
            int cs = GlobalConstants.ChunkSize, lo = int.MaxValue, hi = int.MinValue;
            foreach (ushort h in mc.RainHeightMap) { lo = Math.Min(lo, h); hi = Math.Max(hi, h); }
            int top = sapi.WorldManager.MapSizeY - 1;
            j.Y0 = Math.Max(1, lo - j.Down);
            j.Y1 = Math.Min(top, hi + j.Up);
            if (j.YMin != int.MinValue) j.Y0 = Math.Max(1, Math.Min(j.Y0, j.YMin));
            if (j.YMax != int.MinValue) j.Y1 = Math.Min(top, Math.Max(j.Y1, j.YMax));
            if (j.Y1 - j.Y0 + 1 > MaxHeight) j.Y0 = j.Y1 - MaxHeight + 1;
            for (int cy = j.Y0 / cs; cy <= j.Y1 / cs; cy++)
                if (sapi.World.BlockAccessor.GetChunk(j.Cx, cy, j.Cz) == null) return false;
            j.Rain = (ushort[])mc.RainHeightMap.Clone();
            j.Pal = new Dictionary<string, int> { ["air"] = 0 };
            j.PalList = new List<string> { "air" };
            j.FPal = new Dictionary<string, int> { ["air"] = 0 };
            j.FPalList = new List<string> { "air" };
            j.Runs = new List<int>();
            j.FRuns = new List<int>();
            j.Last = j.FLast = -1;
            j.Count = j.FCount = 0;
            j.Y = j.Y0;
            j.Started = true;
            return true;
        }

        string CodeOf(Block b)
        {
            if (b == null || b.Id == 0 || b.Code == null) return "air";
            if (!codeOf.TryGetValue(b.Id, out string c)) codeOf[b.Id] = c = b.Code.ToShortString();
            return c;
        }

        static void Push(List<int> runs, ref int last, ref int count, int idx)
        {
            if (idx == last) { count++; return; }
            if (count > 0) { runs.Add(last); runs.Add(count); }
            last = idx;
            count = 1;
        }

        static int IndexOf(Dictionary<string, int> pal, List<string> list, string code)
        {
            if (!pal.TryGetValue(code, out int i)) { i = list.Count; pal[code] = i; list.Add(code); }
            return i;
        }

        /// <summary>Whole layers while the tick's budget lasts; true when the column is read.</summary>
        bool Layers(Job j, double t0)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize, bx = j.Cx * cs, bz = j.Cz * cs;
            var pos = new BlockPos(0, 0, 0, 0);
            while (j.Y <= j.Y1)
            {
                if (ba.GetChunk(j.Cx, j.Y / cs, j.Cz) == null)
                {
                    // Unloaded under the look: read again from the start when it is back.
                    j.Started = false;
                    j.AskedAt = 0;
                    j.NotBefore = Now() + 1;
                    return false;
                }
                pos.Y = j.Y;
                for (int z = 0; z < cs; z++)
                    for (int x = 0; x < cs; x++)
                    {
                        pos.X = bx + x;
                        pos.Z = bz + z;
                        int s = IndexOf(j.Pal, j.PalList, CodeOf(ba.GetBlock(pos, BlockLayersAccess.Solid)));
                        Push(j.Runs, ref j.Last, ref j.Count, s);
                        int f = IndexOf(j.FPal, j.FPalList, CodeOf(ba.GetBlock(pos, BlockLayersAccess.Fluid)));
                        Push(j.FRuns, ref j.FLast, ref j.FCount, f);
                    }
                j.Y++;
                if ((Now() - t0) * 1000 >= BudgetMs) return j.Y > j.Y1;
            }
            return true;
        }

        void Finish(Job j)
        {
            if (j.Count > 0) { j.Runs.Add(j.Last); j.Runs.Add(j.Count); }
            if (j.FCount > 0) { j.FRuns.Add(j.FLast); j.FRuns.Add(j.FCount); }
            Directory.CreateDirectory(dir);
            string path = Path.Combine(dir, "c_" + j.Cx + "_" + j.Cz + ".json"), tmp = path + ".tmp";
            // Streamed straight to the file: a JArray of tens of thousands of numbers per column made garbage enough for
            // collector pauses of half a second on the server's thread (14.10 SB11).
            // (By hand: JsonTextWriter.WriteValue drags in an overload with Uri, which the mod's compiler cannot see.)
            using (var sw = new StreamWriter(tmp))
            {
                sw.Write("{\"cx\":"); sw.Write(j.Cx);
                sw.Write(",\"cz\":"); sw.Write(j.Cz);
                sw.Write(",\"size\":"); sw.Write(GlobalConstants.ChunkSize);
                sw.Write(",\"y0\":"); sw.Write(j.Y0);
                sw.Write(",\"h\":"); sw.Write(j.Y1 - j.Y0 + 1);
                sw.Write(",\"ts\":"); sw.Write((long)Now());          // whole seconds: no decimal comma of a Russian locale
                WriteStrings(sw, "palette", j.PalList);
                WriteInts(sw, "runs", j.Runs);
                WriteStrings(sw, "fluidPalette", j.FPalList);
                WriteInts(sw, "fluidRuns", j.FRuns);
                sw.Write(",\"rain\":[");
                for (int i = 0; i < j.Rain.Length; i++) { if (i > 0) sw.Write(','); sw.Write((int)j.Rain[i]); }
                sw.Write("]}");
            }
            File.Move(tmp, path, true);
            j.Runs = j.FRuns = null;
            j.Pal = j.FPal = null;
            doneAt[j.Cx + "," + j.Cz] = Now();
            done++;
            Structures(j.Cx, j.Cz);
        }

        static void WriteInts(StreamWriter sw, string name, List<int> list)
        {
            sw.Write(",\"" + name + "\":[");
            for (int i = 0; i < list.Count; i++) { if (i > 0) sw.Write(','); sw.Write(list[i]); }
            sw.Write(']');
        }

        static void WriteStrings(StreamWriter sw, string name, List<string> list)
        {
            sw.Write(",\"" + name + "\":[");
            for (int i = 0; i < list.Count; i++)
            {
                if (i > 0) sw.Write(',');
                sw.Write('"');
                sw.Write(list[i].Replace("\\", "\\\\").Replace("\"", "\\\""));
                sw.Write('"');
            }
            sw.Write(']');
        }

        readonly Dictionary<string, double> regionAt = new Dictionary<string, double>();

        /// <summary>The generator's structures recorded in the map regions round a column (IMapRegion.GeneratedStructures).</summary>
        void Structures(int cx, int cz)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int size = ba.RegionSize, cs = GlobalConstants.ChunkSize;
            var prop = typeof(IMapRegion).GetProperty("GeneratedStructures");
            if (prop == null) return;
            bool changed = false;
            int x0 = cx * cs, z0 = cz * cs;
            foreach (int dx in new[] { -32, 0, 63 })
                foreach (int dz in new[] { -32, 0, 63 })
                {
                    int rx = (int)Math.Floor((x0 + dx) / (double)size), rz = (int)Math.Floor((z0 + dz) / (double)size);
                    string key = rx + "," + rz;
                    if (regionAt.TryGetValue(key, out double seenAt) && Now() - seenAt < 120) continue;   // a region a column
                    IMapRegion region = ba.GetMapRegion(rx, rz);
                    if (region == null) continue;
                    regionAt[key] = Now();
                    var list = prop.GetValue(region) as System.Collections.IEnumerable;
                    if (list == null) continue;
                    var arr = new JArray();
                    foreach (object it in list)
                    {
                        var gs = it as GeneratedStructure;
                        if (gs == null || gs.Location == null) continue;
                        Cuboidi l = gs.Location;
                        arr.Add(new JObject
                        {
                            ["code"] = gs.Code, ["group"] = gs.Group,
                            ["box"] = new JArray(l.X1, l.Y1, l.Z1, l.X2, l.Y2, l.Z2)
                        });
                    }
                    if (!structures.TryGetValue(key, out JArray old) || !JToken.DeepEquals(old, arr))
                    {
                        structures[key] = arr;
                        changed = true;
                    }
                }
            if (!changed) return;
            var regs = new JObject();
            foreach (var kv in structures) regs[kv.Key] = kv.Value;
            string tmp = structPath + ".tmp";
            File.WriteAllText(tmp, new JObject { ["ts"] = Math.Round(Now(), 1), ["regionSize"] = size, ["regions"] = regs }.ToString(Formatting.None));
            File.Move(tmp, structPath, true);
        }

        void WriteState()
        {
            stateAt = Now();
            if (queue.Count == 0 && done == 0 && lastError == null) return;
            try
            {
                Directory.CreateDirectory(dir);
                Job cur = queue.Count > 0 ? queue[0] : null;
                var o = new JObject
                {
                    ["ts"] = Math.Round(Now(), 1), ["queue"] = queue.Count, ["done"] = done,
                    ["current"] = cur == null ? null : cur.Cx + "," + cur.Cz + (cur.Started ? " y " + cur.Y + "/" + cur.Y1 : " waiting"),
                    ["error"] = lastError
                };
                FileWriter.Put(statePath, o.ToString(Formatting.None), null);      // off the main thread (FolderWatch.cs)
            }
            catch (Exception) { }
        }
    }
}
