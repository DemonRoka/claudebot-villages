using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBuilder
{
    /// <summary>
    /// Server-only job runner. If &lt;dataPath&gt;/claude-job.json exists when the world starts, it
    /// loads the requested area, then surveys terrain and/or places blocks and chiseled blocks,
    /// writes before/after dumps and a report, renames the job to .done and optionally shuts down.
    /// </summary>
    public class ClaudeBuilderSystem : ModSystem
    {
        ICoreServerAPI sapi;
        string jobPath, reportPath;
        JObject job;
        readonly JObject report = new JObject();
        bool busy;
        readonly JArray errors = new JArray();
        readonly Dictionary<string, Block> blockCache = new Dictionary<string, Block>();
        readonly List<BlockPos> latePos = new List<BlockPos>();
        readonly List<int> lateIds = new List<int>();

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            jobPath = Path.Combine(GamePaths.DataPath, "claude-job.json");
            reportPath = Path.Combine(GamePaths.DataPath, "claude-report.json");
            // A server with <data>/claude-job.watch (the architect's lab, 24.11.2026) takes jobs while it runs too: a
            // house set, the land surveyed, a player's edits dumped — with the player in the world, no restart.
            bool watch = File.Exists(Path.Combine(GamePaths.DataPath, "claude-job.watch"));
            if (!File.Exists(jobPath) && !watch)
            {
                Log("no job file, staying idle");
                return;
            }
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, () =>
            {
                if (File.Exists(jobPath)) Begin();
                if (watch)
                {
                    Log("watching for job files");
                    sapi.Event.RegisterGameTickListener(dt =>
                    {
                        if (!busy && File.Exists(jobPath)) Begin();
                    }, 2000);
                }
            });
        }

        void Begin()
        {
            busy = true;
            report.RemoveAll();
            errors.Clear();
            latePos.Clear();
            lateIds.Clear();
            OnRunGame();
        }

        void Log(string s) => sapi.Logger.Notification("[ClaudeBuilder] " + s);

        void OnRunGame()
        {
            try
            {
                job = JObject.Parse(File.ReadAllText(jobPath));
                JArray area = (JArray)job["loadArea"];      // [x1, z1, x2, z2] block columns
                int cs = GlobalConstants.ChunkSize;
                int cx1 = (int)area[0] / cs, cz1 = (int)area[1] / cs, cx2 = (int)area[2] / cs, cz2 = (int)area[3] / cs;
                int pending = (cx2 - cx1 + 1) * (cz2 - cz1 + 1);
                Log($"loading {pending} chunk columns");
                for (int cx = cx1; cx <= cx2; cx++)
                {
                    for (int cz = cz1; cz <= cz2; cz++)
                    {
                        sapi.WorldManager.LoadChunkColumnPriority(cx, cz, new ChunkLoadOptions
                        {
                            KeepLoaded = true,
                            OnLoaded = () => Interlocked.Decrement(ref pending)
                        });
                    }
                }
                int ticks = 0;
                long listener = 0;
                listener = sapi.Event.RegisterGameTickListener(dt =>
                {
                    ticks++;
                    if (Volatile.Read(ref pending) > 0 && ticks < 1200) return;
                    sapi.Event.UnregisterGameTickListener(listener);
                    report["chunkColumnsNotLoaded"] = Volatile.Read(ref pending);
                    RunJob();
                }, 100);
            }
            catch (Exception e)
            {
                Fail(e);
            }
        }

        void RunJob()
        {
            try
            {
                var sw = System.Diagnostics.Stopwatch.StartNew();
                report["spawn"] = SpawnArray();
                bool go = job["preflight"] == null || Preflight((JObject)job["preflight"]);
                if (go && job["restore"] != null) foreach (JObject r in (JArray)job["restore"]) Restore(r);
                if (go && job["removeFallingEntities"] is JArray fallBox) RemoveFallingEntities(fallBox);
                if (job["survey"] != null) Survey((JObject)job["survey"]);
                if (job["dumps"] != null) foreach (JObject d in (JArray)job["dumps"]) Dump((string)d["out"], (JArray)d["bbox"]);
                if (go && job["build"] != null) Build((JObject)job["build"]);
                if (!go) Log("preflight failed: nothing was changed");
                report["seconds"] = Math.Round(sw.Elapsed.TotalSeconds, 2);
                report["ok"] = errors.Count == 0;
            }
            catch (Exception e)
            {
                errors.Add(e.ToString());
                report["ok"] = false;
            }
            Finish();
        }

        JArray SpawnArray()
        {
            var sp = sapi.World.DefaultSpawnPosition;
            return sp == null ? null : new JArray(sp.X, sp.Y, sp.Z);
        }

        // The in-game source compiler does not reference System.Linq, so these helpers stay loop-based.
        static JArray PaletteArray(Dictionary<string, int> palette)
        {
            var arr = new string[palette.Count];
            foreach (var kv in palette) arr[kv.Value] = kv.Key;
            var j = new JArray();
            foreach (var s in arr) j.Add(s);
            return j;
        }

        static JArray IntsToJArray(int[] values)
        {
            var j = new JArray();
            foreach (int v in values) j.Add(v);
            return j;
        }

        static IntArrayAttribute IntArr(int[] v)
        {
            var a = new IntArrayAttribute();
            a.value = v;
            return a;
        }

        // Commit() returns List<BlockUpdate>, a type the in-game compiler cannot resolve, so call it by reflection.
        static void CommitBulk(IBulkBlockAccessor bulk)
        {
            bulk.GetType().GetMethod("Commit", Type.EmptyTypes).Invoke(bulk, null);
        }

        Block GetBlockByCode(string code)
        {
            if (blockCache.TryGetValue(code, out Block b)) return b;
            b = sapi.World.GetBlock(new AssetLocation(code));
            blockCache[code] = b;
            if (b == null) errors.Add("unknown block code: " + code);
            return b;
        }

        // ------------------------------------------------------------------ survey
        void Survey(JObject s)
        {
            int x0 = (int)s["x0"], z0 = (int)s["z0"], size = (int)s["size"], depth = (int)(s["depth"] ?? 32);
            var ba = sapi.World.BlockAccessor;
            var palette = new Dictionary<string, int>();
            var sb = new StringBuilder();
            var pos = new BlockPos(0, 0, 0, 0);
            sb.Append("[");
            for (int dz = 0; dz < size; dz++)
            {
                for (int dx = 0; dx < size; dx++)
                {
                    int x = x0 + dx, z = z0 + dz;
                    int rain = ba.GetRainMapHeightAt(x, z);
                    int ytop = rain + 2;
                    if (dx + dz > 0) sb.Append(",");
                    sb.Append("[").Append(ytop).Append(",[");
                    for (int k = 0; k < depth; k++)
                    {
                        pos.Set(x, ytop - k, z);
                        Block bl = ba.GetBlock(pos);
                        string code = bl?.Code?.ToString() ?? "null";
                        if (!palette.TryGetValue(code, out int idx))
                        {
                            idx = palette.Count;
                            palette[code] = idx;
                        }
                        if (k > 0) sb.Append(",");
                        sb.Append(idx);
                    }
                    sb.Append("]]");
                }
            }
            sb.Append("]");
            var pal = PaletteArray(palette);
            string head = new JObject
            {
                ["x0"] = x0, ["z0"] = z0, ["size"] = size, ["base"] = s["base"],
                ["spawn"] = SpawnArray(), ["palette"] = pal
            }.ToString(Newtonsoft.Json.Formatting.None);
            string outPath = (string)s["out"];
            File.WriteAllText(outPath, head.Substring(0, head.Length - 1) + ",\"cols\":" + sb + "}");
            report["survey"] = new JObject { ["out"] = outPath, ["columns"] = size * size, ["palette"] = pal.Count };
            Log($"survey written: {size}x{size} columns, palette {pal.Count}");
        }

        // ------------------------------------------------------------------ build
        void Build(JObject b)
        {
            var ba = sapi.World.BlockAccessor;
            JArray bbox = (JArray)b["bbox"];
            if (b["naturalOnly"] != null && !AreaIsNatural(bbox, (JArray)b["naturalOnly"]))
            {
                report["build"] = new JObject { ["aborted"] = "area is not untouched nature, nothing was changed" };
                Log("build aborted: the area contains non-natural blocks");
                return;
            }
            if (b["removeFallingEntities"] != null && (bool)b["removeFallingEntities"]) RemoveFallingEntities(bbox);
            if (b["before"] != null) Dump((string)b["before"], bbox);

            var bulk = sapi.World.GetBlockAccessorBulkUpdate(true, true);
            int placed = 0, filled = 0;
            // boxes filled with one block (inclusive bounds): terrain levelling and clearing, staged before the blocks
            if (b["fills"] != null)
            {
                foreach (JArray f in (JArray)b["fills"])
                {
                    Block fb = GetBlockByCode((string)f[6]);
                    if (fb == null) continue;
                    for (int y = (int)f[1]; y <= (int)f[4]; y++)
                        for (int z = (int)f[2]; z <= (int)f[5]; z++)
                            for (int x = (int)f[0]; x <= (int)f[3]; x++)
                            {
                                bulk.SetBlock(fb.BlockId, new BlockPos(x, y, z, 0));
                                filled++;
                            }
                }
                report["filled"] = filled;
            }
            foreach (JArray e in (JArray)b["blocks"])
            {
                Block bl = GetBlockByCode((string)e[3]);
                if (bl == null) continue;
                var bp = new BlockPos((int)e[0], (int)e[1], (int)e[2], 0);
                if (e.Count > 4 && e[4] is JObject attrs)
                {
                    // block entity blocks (clutter, vessels, lanterns...) read these from the stack in OnBlockPlaced
                    var st = new ItemStack(bl);
                    foreach (var kv in attrs)
                    {
                        switch (kv.Value.Type)
                        {
                            case JTokenType.Integer: st.Attributes.SetInt(kv.Key, (int)kv.Value); break;
                            case JTokenType.Float: st.Attributes.SetFloat(kv.Key, (float)kv.Value); break;
                            case JTokenType.Boolean: st.Attributes.SetBool(kv.Key, (bool)kv.Value); break;
                            default: st.Attributes.SetString(kv.Key, (string)kv.Value); break;
                        }
                    }
                    bulk.SetBlock(bl.BlockId, bp, st);
                }
                else bulk.SetBlock(bl.BlockId, bp);
                placed++;
            }
            // Chiseled blocks are placed the way the game places them from an item: the stack carries
            // the microblock attributes and OnBlockPlaced (run during Commit) initialises the entity.
            Block chisel = GetBlockByCode((string)(b["chiselBlock"] ?? "game:chiseledblock"));
            var chisels = (JArray)b["chisels"];
            var chiselData = new Dictionary<string, int[][]>();
            foreach (JObject c in chisels)
            {
                JArray p = (JArray)c["pos"];
                var pos = new BlockPos((int)p[0], (int)p[1], (int)p[2], 0);
                var matsJ = (JArray)c["materials"];
                int[] ids = new int[matsJ.Count];
                int[] avail = new int[matsJ.Count];
                bool missing = false;
                for (int i = 0; i < matsJ.Count; i++)
                {
                    Block m = GetBlockByCode((string)matsJ[i]);
                    if (m == null) { missing = true; break; }
                    ids[i] = m.BlockId;
                    avail[i] = 4096;
                }
                if (missing) continue;
                var cubJ = (JArray)c["cuboids"];
                int[] cuboids = new int[cubJ.Count];
                for (int i = 0; i < cubJ.Count; i++)
                {
                    var a = (JArray)cubJ[i];
                    cuboids[i] = (int)BlockEntityMicroBlock.ToUint((int)a[0], (int)a[1], (int)a[2], (int)a[3], (int)a[4], (int)a[5], (int)a[6]);
                }
                var st = new ItemStack(chisel);
                st.Attributes["materials"] = IntArr(ids);
                st.Attributes["cuboids"] = IntArr(cuboids);
                st.Attributes["availMaterialQuantities"] = IntArr(avail);
                bulk.SetBlock(chisel.BlockId, pos, st);
                chiselData[pos.X + "," + pos.Y + "," + pos.Z] = new[] { ids, cuboids, avail };
            }
            CommitBulk(bulk);
            Log($"committed {placed} blocks and {chiselData.Count} chiseled blocks");

            // water and other liquids live in the separate fluid layer; commit them after the solid blocks
            if (b["fluids"] != null)
            {
                var fbulk = sapi.World.GetBlockAccessorBulkUpdate(true, true);
                int nf = 0;
                foreach (JArray e in (JArray)b["fluids"])
                {
                    Block fl = GetBlockByCode((string)e[3]);
                    if (fl == null) continue;
                    fbulk.SetBlock(fl.BlockId, new BlockPos((int)e[0], (int)e[1], (int)e[2], 0), BlockLayersAccess.Fluid);
                    nf++;
                }
                CommitBulk(fbulk);
                report["fluids"] = nf;
            }

            // Verify every chiseled block got its voxels; repair through tree attributes if not.
            int chiselOk = 0, repaired = 0;
            foreach (JObject c in chisels)
            {
                JArray p = (JArray)c["pos"];
                var pos = new BlockPos((int)p[0], (int)p[1], (int)p[2], 0);
                if (!chiselData.TryGetValue(pos.X + "," + pos.Y + "," + pos.Z, out int[][] data)) continue;
                try
                {
                    var be = ba.GetBlockEntity(pos) as BlockEntityMicroBlock;
                    if (be == null)
                    {
                        errors.Add($"no microblock entity at {pos}");
                        continue;
                    }
                    var t = new TreeAttribute();
                    be.ToTreeAttributes(t);
                    var cub = (t["cuboids"] as IntArrayAttribute)?.value;
                    if (cub == null || cub.Length == 0)
                    {
                        t["materials"] = IntArr(data[0]);
                        t["cuboids"] = IntArr(data[1]);
                        t["availMaterialQuantities"] = IntArr(data[2]);
                        be.FromTreeAttributes(t, sapi.World);
                        be.MarkDirty(true);
                        repaired++;
                    }
                    chiselOk++;
                }
                catch (Exception ex)
                {
                    errors.Add($"chisel at {pos}: {ex.Message}");
                }
            }
            report["chiselsRepaired"] = repaired;
            report["build"] = new JObject { ["blocks"] = placed, ["chisels"] = chisels.Count, ["chiselsOk"] = chiselOk };
            Log($"chiseled blocks configured: {chiselOk}/{chisels.Count}");

            // Roofing beams: like the game's beam placer, a host block (a beam block) keeps the list of beams
            // in its SupportBeam behaviour; start and end are relative to the host position.
            if (b["beams"] != null)
            {
                int hosts = 0, added = 0, stored = 0;
                foreach (JObject h in (JArray)b["beams"])
                {
                    JArray hp = (JArray)h["host"];
                    var hpos = new BlockPos((int)hp[0], (int)hp[1], (int)hp[2], 0);
                    Block hostBlock = GetBlockByCode((string)h["code"]);
                    if (hostBlock == null) continue;
                    ba.SetBlock(hostBlock.BlockId, hpos);
                    var be = ba.GetBlockEntity(hpos);
                    var beh = be?.GetBehavior<BEBehaviorSupportBeam>();
                    if (beh == null)
                    {
                        errors.Add($"no support beam entity at {hpos}");
                        continue;
                    }
                    hosts++;
                    foreach (JArray e in (JArray)h["list"])
                    {
                        Block beamBlock = GetBlockByCode((string)e[6]);
                        if (beamBlock == null) continue;
                        beh.AddBeam(new Vec3f((float)e[0], (float)e[1], (float)e[2]),
                                    new Vec3f((float)e[3], (float)e[4], (float)e[5]), BlockFacing.UP, beamBlock);
                        added++;
                    }
                    be.MarkDirty(true);
                    stored += beh.Beams?.Length ?? 0;
                }
                report["beams"] = new JObject { ["hosts"] = hosts, ["added"] = added, ["stored"] = stored };
                Log($"roofing beams: {added} added on {hosts} hosts, {stored} stored");
            }

            // Real doors: the base block gets its door entity state (rotation, mirrored leaf, double-door links),
            // then the game's own door behaviour places the multiblock parts above it.
            if (b["doors"] != null)
            {
                int nd = 0;
                var setup = typeof(BEBehaviorDoor).GetMethod("SetupRotationsAndColSelBoxes",
                    System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance);
                foreach (JObject d in (JArray)b["doors"])
                {
                    Block db = GetBlockByCode((string)d["code"]);
                    if (db == null) continue;
                    JArray p = (JArray)d["pos"];
                    var dp = new BlockPos((int)p[0], (int)p[1], (int)p[2], 0);
                    ba.SetBlock(db.BlockId, dp);
                    var be = ba.GetBlockEntity(dp);
                    var dbeh = be?.GetBehavior<BEBehaviorDoor>();
                    if (dbeh == null)
                    {
                        errors.Add($"no door entity at {dp}");
                        continue;
                    }
                    var t = new TreeAttribute();
                    be.ToTreeAttributes(t);
                    t.SetFloat("rotateYRad", (float)d["rot"]);
                    t.SetBool("invertHandles", (bool)(d["invert"] ?? false));
                    t.SetBool("opened", (bool)(d["opened"] ?? false));
                    if (d["left"] is JArray l) t.SetVec3i("leftDoorPos", new Vec3i((int)l[0], (int)l[1], (int)l[2]));
                    if (d["right"] is JArray rgt) t.SetVec3i("rightDoorPos", new Vec3i((int)rgt[0], (int)rgt[1], (int)rgt[2]));
                    be.FromTreeAttributes(t, sapi.World);
                    setup?.Invoke(dbeh, new object[] { false });
                    db.GetBehavior<BlockBehaviorDoor>()?.placeMultiblockParts(sapi.World, dp);
                    be.MarkDirty(true);
                    nd++;
                }
                report["doors"] = nd;
                Log($"doors placed: {nd}");
            }

            // Decor (carpets and the like) lies on a face of an existing block: [x, y, z, code, face]
            if (b["decors"] != null)
            {
                int ndec = 0;
                foreach (JArray e in (JArray)b["decors"])
                {
                    Block dec = GetBlockByCode((string)e[3]);
                    if (dec == null) continue;
                    if (ba.SetDecor(dec, new BlockPos((int)e[0], (int)e[1], (int)e[2], 0), BlockFacing.FromCode((string)e[4]))) ndec++;
                    else errors.Add($"decor not placed at {e[0]},{e[1]},{e[2]} ({(string)e[3]})");
                }
                report["decors"] = ndec;
            }

            // Blocks that hang from or stand on chiseled blocks (chandeliers, candles) go in last, one by one,
            // so the block they attach to is complete when their placement checks run.
            if (b["late"] != null)
            {
                int lateOk = 0;
                var lateLost = new JArray();
                foreach (JArray e in (JArray)b["late"])
                {
                    Block bl = GetBlockByCode((string)e[3]);
                    if (bl == null) continue;
                    var lp = new BlockPos((int)e[0], (int)e[1], (int)e[2], 0);
                    ba.SetBlock(bl.BlockId, lp);
                    latePos.Add(lp);
                    lateIds.Add(bl.BlockId);
                    if (ba.GetBlock(lp)?.Id == bl.BlockId) lateOk++;
                    else lateLost.Add($"{lp} {(string)e[3]}");
                }
                report["late"] = new JObject { ["placed"] = lateOk, ["lost"] = lateLost };
                Log($"late blocks placed: {lateOk}");
            }
            if (b["after"] != null) Dump((string)b["after"], bbox);
        }

        /// <summary>
        /// Puts every block of an earlier area dump back (e.g. the "before" dump of a build = undo).
        /// If an "after" dump is given, cells that players changed since the build are reported first.
        /// </summary>
        void Restore(JObject r)
        {
            var ba = sapi.World.BlockAccessor;
            var dump = JObject.Parse(File.ReadAllText((string)r["from"]));
            JArray bbox = (JArray)dump["bbox"], pal = (JArray)dump["palette"], cells = (JArray)dump["cells"];
            JArray afterPal = null, afterCells = null;
            if (r["after"] != null && File.Exists((string)r["after"]))
            {
                var after = JObject.Parse(File.ReadAllText((string)r["after"]));
                afterPal = (JArray)after["palette"];
                afterCells = (JArray)after["cells"];
            }
            var bulk = sapi.World.GetBlockAccessorBulkUpdate(true, true);
            var pos = new BlockPos(0, 0, 0, 0);
            var changedByPlayers = new JArray();
            int i = 0, set = 0;
            for (int y = (int)bbox[1]; y <= (int)bbox[4]; y++)
                for (int z = (int)bbox[2]; z <= (int)bbox[5]; z++)
                    for (int x = (int)bbox[0]; x <= (int)bbox[3]; x++, i++)
                    {
                        pos.Set(x, y, z);
                        string want = (string)pal[(int)cells[i]];
                        string now = ba.GetBlock(pos)?.Code?.ToString() ?? "null";
                        if (afterCells != null && now != (string)afterPal[(int)afterCells[i]] && changedByPlayers.Count < 50)
                            changedByPlayers.Add($"{x},{y},{z} {now}");
                        if (now == want) continue;
                        Block bl = GetBlockByCode(want);
                        if (bl == null) continue;
                        bulk.SetBlock(bl.BlockId, new BlockPos(x, y, z, 0));
                        set++;
                    }
            CommitBulk(bulk);
            var res = new JObject { ["from"] = (string)r["from"], ["blocksSet"] = set, ["changedSinceBuild"] = changedByPlayers };
            if (report["restore"] == null) report["restore"] = new JArray();
            ((JArray)report["restore"]).Add(res);
            Log($"restored {set} blocks from {(string)r["from"]}");
        }

        /// <summary>
        /// Checks before anything is changed: the new area must be untouched nature except the old build ("exclude"),
        /// and in the old build no player may have placed blocks of their own since its "after" dump.
        /// Natural changes (grass growing) and removed build blocks are fine: the old build is replaced anyway.
        /// </summary>
        bool Preflight(JObject p)
        {
            var ba = sapi.World.BlockAccessor;
            JArray bbox = (JArray)p["bbox"];
            JArray ex = p["exclude"] as JArray;
            JArray prefixes = (JArray)p["naturalOnly"];
            var allowed = new string[prefixes.Count];
            for (int i = 0; i < prefixes.Count; i++) allowed[i] = (string)prefixes[i];
            var offenders = new JArray();
            var changed = new JArray();
            var pos = new BlockPos(0, 0, 0, 0);
            for (int y = (int)bbox[1]; y <= (int)bbox[4]; y++)
                for (int z = (int)bbox[2]; z <= (int)bbox[5]; z++)
                    for (int x = (int)bbox[0]; x <= (int)bbox[3]; x++)
                    {
                        if (ex != null && x >= (int)ex[0] && y >= (int)ex[1] && z >= (int)ex[2]
                            && x <= (int)ex[3] && y <= (int)ex[4] && z <= (int)ex[5]) continue;
                        pos.Set(x, y, z);
                        string path = ba.GetBlock(pos)?.Code?.Path ?? "null";
                        if (!IsNatural(path, allowed) && offenders.Count < 50) offenders.Add($"{x},{y},{z} {path}");
                    }
            if (p["after"] != null && File.Exists((string)p["after"]))
            {
                var after = JObject.Parse(File.ReadAllText((string)p["after"]));
                JArray ab = (JArray)after["bbox"], pal = (JArray)after["palette"], cells = (JArray)after["cells"];
                int i = 0;
                for (int y = (int)ab[1]; y <= (int)ab[4]; y++)
                    for (int z = (int)ab[2]; z <= (int)ab[5]; z++)
                        for (int x = (int)ab[0]; x <= (int)ab[3]; x++, i++)
                        {
                            pos.Set(x, y, z);
                            string now = ba.GetBlock(pos)?.Code?.ToString() ?? "null";
                            string then = (string)pal[(int)cells[i]];
                            if (now == then) continue;
                            string nowPath = now.IndexOf(':') >= 0 ? now.Substring(now.IndexOf(':') + 1) : now;
                            if (!IsNatural(nowPath, allowed) && changed.Count < 50) changed.Add($"{x},{y},{z} {then} -> {now}");
                        }
            }
            bool ok = offenders.Count == 0 && changed.Count == 0;
            report["preflight"] = new JObject { ["ok"] = ok, ["nonNatural"] = offenders, ["placedByPlayers"] = changed };
            return ok;
        }

        static bool IsNatural(string path, string[] allowed)
        {
            foreach (var a in allowed) if (path.StartsWith(a)) return true;
            return false;
        }

        /// <summary>
        /// A falling-block entity remembers where it started and clears that cell every time its chunk loads, so one
        /// left behind (a chandelier that fell before) keeps erasing whatever is later built there. Remove those whose
        /// start or position is in the area. Found by class name to keep the mod free of extra assembly references.
        /// </summary>
        void RemoveFallingEntities(JArray bbox)
        {
            double cx = ((int)bbox[0] + (int)bbox[3] + 1) / 2.0, cy = ((int)bbox[1] + (int)bbox[4] + 1) / 2.0;
            double cz = ((int)bbox[2] + (int)bbox[5] + 1) / 2.0;
            float hr = (float)Math.Max((int)bbox[3] - (int)bbox[0], (int)bbox[5] - (int)bbox[2]) / 2 + 16;
            float vr = (float)((int)bbox[4] - (int)bbox[1]) / 2 + 16;
            var found = sapi.World.GetEntitiesAround(new Vec3d(cx, cy, cz), hr, vr, e => e.GetType().Name == "EntityBlockFalling");
            var gone = new JArray();
            foreach (var e in found)
            {
                var ip = e.GetType().GetField("initialPos")?.GetValue(e) as BlockPos;
                var blk = e.GetType().GetProperty("Block")?.GetValue(e) as Block;
                gone.Add($"start {ip?.X},{ip?.Y},{ip?.Z} {blk?.Code} now {e.ServerPos.X:0.0},{e.ServerPos.Y:0.0},{e.ServerPos.Z:0.0}");
                e.Die(EnumDespawnReason.Removed);
            }
            report["fallingEntitiesRemoved"] = gone;
            Log($"falling-block entities removed: {gone.Count}");
        }

        /// <summary>True when every block in the box has a code path starting with one of the allowed (natural) prefixes.</summary>
        bool AreaIsNatural(JArray bbox, JArray prefixes)
        {
            var ba = sapi.World.BlockAccessor;
            var allowed = new string[prefixes.Count];
            for (int i = 0; i < prefixes.Count; i++) allowed[i] = (string)prefixes[i];
            var offenders = new JArray();
            var pos = new BlockPos(0, 0, 0, 0);
            for (int y = (int)bbox[1]; y <= (int)bbox[4]; y++)
                for (int z = (int)bbox[2]; z <= (int)bbox[5]; z++)
                    for (int x = (int)bbox[0]; x <= (int)bbox[3]; x++)
                    {
                        pos.Set(x, y, z);
                        string path = ba.GetBlock(pos)?.Code?.Path ?? "null";
                        bool ok = false;
                        foreach (var p in allowed) if (path.StartsWith(p)) { ok = true; break; }
                        if (!ok && offenders.Count < 50) offenders.Add($"{x},{y},{z} {path}");
                    }
            if (offenders.Count > 0) report["nonNatural"] = offenders;
            return offenders.Count == 0;
        }

        /// <summary>Writes every block in the box (palette-coded) plus microblock data, for verification and undo.</summary>
        void Dump(string path, JArray bbox)
        {
            var ba = sapi.World.BlockAccessor;
            int x1 = (int)bbox[0], y1 = (int)bbox[1], z1 = (int)bbox[2], x2 = (int)bbox[3], y2 = (int)bbox[4], z2 = (int)bbox[5];
            var palette = new Dictionary<string, int>();
            var cells = new StringBuilder("[");
            var micro = new JArray();
            var beams = new JArray();                     // roofing beam hosts: [x, y, z, number of beams]
            var doors = new JArray();                     // doors: [x, y, z, rotation, mirrored, opened, has left, has right]
            var decors = new JArray();                    // decor (carpets...): [x, y, z, code, code...]
            var pos = new BlockPos(0, 0, 0, 0);
            bool first = true;
            for (int y = y1; y <= y2; y++)
                for (int z = z1; z <= z2; z++)
                    for (int x = x1; x <= x2; x++)
                    {
                        pos.Set(x, y, z);
                        Block bl = ba.GetBlock(pos);
                        string code = bl?.Code?.ToString() ?? "null";
                        if (!palette.TryGetValue(code, out int idx)) { idx = palette.Count; palette[code] = idx; }
                        if (!first) cells.Append(",");
                        first = false;
                        cells.Append(idx);
#pragma warning disable CS0618
                        Block[] dec = ba.GetDecors(pos);          // the in-game compiler lacks System.Collections for GetSubDecors
#pragma warning restore CS0618
                        if (dec != null)
                        {
                            var de = new JArray(x, y, z);
                            foreach (var d in dec) if (d != null) de.Add(d.Code.ToString());
                            if (de.Count > 3) decors.Add(de);
                        }
                        var sbeh = ba.GetBlockEntity(pos)?.GetBehavior<BEBehaviorSupportBeam>();
                        if (sbeh != null) beams.Add(new JArray(x, y, z, sbeh.Beams?.Length ?? 0));
                        var dbh = ba.GetBlockEntity(pos)?.GetBehavior<BEBehaviorDoor>();
                        if (dbh != null) doors.Add(new JArray(x, y, z, Math.Round(dbh.RotateYRad, 3), dbh.InvertHandles, dbh.Opened,
                                                              dbh.LeftDoor != null, dbh.RightDoor != null));
                        if (ba.GetBlockEntity(pos) is BlockEntityMicroBlock mb)
                        {
                            var t = new TreeAttribute();
                            mb.ToTreeAttributes(t);
                            var mats = (t["materials"] as IntArrayAttribute)?.value ?? new int[0];
                            var cub = (t["cuboids"] as IntArrayAttribute)?.value ?? new int[0];
                            var matCodes = new JArray();
                            foreach (int id in mats) matCodes.Add(sapi.World.GetBlock(id)?.Code?.ToString() ?? "?");
                            var keys = new JArray();
                            foreach (var kv in t) keys.Add(kv.Key);
                            micro.Add(new JObject
                            {
                                ["pos"] = new JArray(x, y, z),
                                ["materials"] = matCodes,
                                ["cuboids"] = IntsToJArray(cub),
                                ["keys"] = keys
                            });
                        }
                    }
            cells.Append("]");
            var head = new JObject
            {
                ["bbox"] = bbox, ["order"] = "y,z,x",
                ["palette"] = PaletteArray(palette),
                ["micro"] = micro,
                ["beams"] = beams,
                ["doors"] = doors,
                ["decors"] = decors
            }.ToString(Newtonsoft.Json.Formatting.None);
            File.WriteAllText(path, head.Substring(0, head.Length - 1) + ",\"cells\":" + cells + "}");
            Log($"dumped area to {path}");
        }

        // ------------------------------------------------------------------ finish
        void Fail(Exception e)
        {
            errors.Add(e.ToString());
            report["ok"] = false;
            Finish();
        }

        void Finish()
        {
            report["errors"] = errors;
            File.WriteAllText(reportPath, report.ToString());
            try { File.Move(jobPath, jobPath + ".done", true); } catch (Exception e) { Log("could not rename job: " + e.Message); }
            Log("job finished, ok=" + report["ok"]);
            if (latePos.Count > 0)
            {
                // falling blocks detach a tick later: look again after a few seconds and add the result to the report
                sapi.Event.RegisterCallback(dt =>
                {
                    int still = 0;
                    var gone = new JArray();
                    for (int i = 0; i < latePos.Count; i++)
                    {
                        if (sapi.World.BlockAccessor.GetBlock(latePos[i])?.Id == lateIds[i]) still++;
                        else gone.Add(latePos[i].ToString());
                    }
                    report["lateAfter3s"] = new JObject { ["still"] = still, ["gone"] = gone };
                    File.WriteAllText(reportPath, report.ToString());
                    Log($"late blocks still in place after 3 s: {still}/{latePos.Count}");
                    busy = false;
                }, 3000);
            }
            else busy = false;
            if (job != null && (bool)(job["shutdown"] ?? false))
            {
                Log("shutting down as requested");
                sapi.Event.RegisterCallback(dt => sapi.Server.ShutDown(), 6000);
            }
        }
    }
}
