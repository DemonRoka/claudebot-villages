using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;

namespace ClaudeBot
{
    /// <summary>
    /// The buildings as they stand: a box round each one (kept in the savegame "claudebot-boxes", listed in
    /// claudebots/buildings.json) looked over every couple of minutes without anyone asking. What lies in the box goes to
    /// claudebots/buildings/&lt;id&gt;.json for the admin panel's library — a palette of block codes and a cell each — with
    /// the time it last changed, how many cells changed then, and the building blocks just outside the box (the building
    /// grew out of it). The boxes come from the manager's order "box" (the panel puts them round the village's
    /// buildings on its own; a rebuild sets the new one).
    /// </summary>
    public class BuildingBoxes : ModSystem
    {
        internal class Box
        {
            internal int Id;
            internal string Name, Owner, Village, Plan, Kind, Note;
            internal int[] B = new int[6];          // x1, y1, z1, x2, y2, z2 (inclusive)
            internal double T, Scanned, Changed;
            internal int Diff, Blocks, Spill;
            internal string Hash;
            internal int[] Cells;                   // the last look, palette indices (not kept in the savegame)
            internal List<string> Palette;

            internal int W => B[3] - B[0] + 1;
            internal int H => B[4] - B[1] + 1;
            internal int D => B[5] - B[2] + 1;

            internal JObject ToJson()
            {
                var o = new JObject
                {
                    ["id"] = Id, ["name"] = Name, ["box"] = new JArray(B[0], B[1], B[2], B[3], B[4], B[5]),
                    ["size"] = new JArray(W, H, D), ["t"] = Math.Round(T), ["scanned"] = Math.Round(Scanned),
                    ["changed"] = Math.Round(Changed), ["diff"] = Diff, ["blocks"] = Blocks, ["spill"] = Spill
                };
                if (Owner != null) o["owner"] = Owner;
                if (Village != null) o["village"] = Village;
                if (Plan != null) o["plan"] = Plan;
                if (Kind != null) o["kind"] = Kind;
                if (Note != null) o["note"] = Note;
                if (Hash != null) o["hash"] = Hash;
                return o;
            }

            internal static Box FromJson(JObject o)
            {
                var b = new Box
                {
                    Id = (int?)o["id"] ?? 0, Name = (string)o["name"], Owner = (string)o["owner"], Village = (string)o["village"],
                    Plan = (string)o["plan"], Kind = (string)o["kind"], Note = (string)o["note"], Hash = (string)o["hash"],
                    T = (double?)o["t"] ?? 0, Scanned = (double?)o["scanned"] ?? 0, Changed = (double?)o["changed"] ?? 0,
                    Diff = (int?)o["diff"] ?? 0, Blocks = (int?)o["blocks"] ?? 0, Spill = (int?)o["spill"] ?? 0
                };
                if (o["box"] is JArray a && a.Count >= 6) for (int i = 0; i < 6; i++) b.B[i] = (int)a[i];
                return b;
            }
        }

        // Blocks that someone built (for the look round the box: has the building grown out of it?).
        static readonly string[] Built = { "log-placed-", "debarkedlog-", "planks-", "plankslab", "plankstairs", "slantedroofing",
            "cobblestone", "stonebricks", "brick", "mudbrick", "daub", "plaster", "door-", "trapdoor-", "glasspane", "window",
            "bed-", "chest", "storagevessel", "groundstorage", "supportbeam", "woodenfence", "drystonefence", "ladder",
            "clayoven", "firepit", "forge", "quern", "barrel", "shelf", "table", "chair", "chiseledblock", "multiblock" };

        const double Every = 120;                   // seconds between two looks at one box
        const int MaxCells = 32768;                 // a box no bigger than this (a big barn is a few thousand)

        ICoreServerAPI sapi;
        readonly List<Box> boxes = new List<Box>();
        int nextId = 1;
        string dir, listPath;
        bool loaded, dirty;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        internal static BuildingBoxes Of(ICoreServerAPI api) => api.ModLoader.GetModSystem<BuildingBoxes>();

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            dir = Path.Combine(GamePaths.DataPath, "claudebots", "buildings");
            listPath = Path.Combine(GamePaths.DataPath, "claudebots", "buildings.json");
            api.Event.SaveGameLoaded += Load;
            api.Event.GameWorldSave += Save;
            api.Event.RegisterGameTickListener(TickWatch.Watched("buildings", Tick), 5000);
        }

        void Save()
        {
            string data = Json(false).ToString(Formatting.None);
            sapi.WorldManager.SaveGame.StoreData("claudebot-boxes", Encoding.UTF8.GetBytes(data));
            sapi.Logger.Debug("[ClaudeBot] building boxes saved: " + boxes.Count + ", " + data.Length + " chars");
        }

        void Load()
        {
            try
            {
                byte[] data = sapi.WorldManager.SaveGame.GetData("claudebot-boxes");
                if (data != null)
                {
                    JObject m = JObject.Parse(Encoding.UTF8.GetString(data));
                    nextId = (int?)m["next"] ?? 1;
                    if (m["boxes"] is JArray arr)
                    {
                        for (int i = 0; i < arr.Count; i++)
                        {
                            if (!(arr[i] is JObject o)) continue;
                            Box b = Box.FromJson(o);
                            if (b.Id <= 0) continue;
                            boxes.Add(b);
                            if (b.Id >= nextId) nextId = b.Id + 1;
                        }
                    }
                }
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot read the building boxes: " + e.Message);
            }
            loaded = true;
            Directory.CreateDirectory(dir);
            // The last look of each box from its file: the first look after a restart tells what changed meanwhile.
            foreach (Box b in boxes)
            {
                try
                {
                    string f = Path.Combine(dir, b.Id + ".json");
                    if (!File.Exists(f)) continue;
                    JObject snap = JObject.Parse(File.ReadAllText(f));
                    var pal = snap["palette"] as JArray;
                    var cells = snap["cells"] as JArray;
                    if (pal == null || cells == null || cells.Count != b.W * b.H * b.D) continue;
                    b.Palette = new List<string>();
                    for (int i = 0; i < pal.Count; i++) b.Palette.Add((string)pal[i]);
                    b.Cells = new int[cells.Count];
                    for (int i = 0; i < cells.Count; i++) b.Cells[i] = (int)cells[i];
                }
                catch (Exception) { }
            }
            sapi.Logger.Notification("[ClaudeBot] building boxes: " + boxes.Count + " (next " + nextId + ")");
            WriteList();
        }

        JObject Json(bool forFile)
        {
            var arr = new JArray();
            foreach (Box b in boxes) arr.Add(b.ToJson());
            var m = new JObject { ["next"] = nextId, ["boxes"] = arr };
            if (forFile)
            {
                m["ts"] = Math.Round(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0, 2);
                m["every"] = Every;
            }
            return m;
        }

        void WriteList()
        {
            dirty = false;
            Write(listPath, Json(true));
        }

        void Write(string path, JObject o)
        {
            try
            {
                string tmp = path + ".tmp";
                File.WriteAllText(tmp, o.ToString(Formatting.None));
                File.Move(tmp, path, true);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write " + Path.GetFileName(path) + ": " + e.Message);
            }
        }

        static double Now() => DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;

        // ---- looking the boxes over ----

        /// <summary>Every 5 s: the box looked at longest ago, if that was Every seconds ago or more (and its place is loaded).</summary>
        void Tick(float dt)
        {
            if (!loaded || boxes.Count == 0)
            {
                if (dirty) WriteList();
                return;
            }
            Box due = null;
            foreach (Box b in boxes) if (due == null || b.Scanned < due.Scanned) due = b;
            if (due != null && Now() - due.Scanned >= Every) Scan(due);
            if (dirty) WriteList();
        }

        static bool IsBuilt(string code)
        {
            foreach (string p in Built) if (code.StartsWith(p, StringComparison.Ordinal)) return true;
            return false;
        }

        /// <summary>
        /// What lies in a box now: its snapshot file (palette and cells, y, then z, then x), when it last changed and by how
        /// many cells, and the built blocks just round it. False when its place is not loaded (the last look stays).
        /// </summary>
        internal bool Scan(Box b)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var p = new BlockPos(0, 0, 0, 0);
            int[][] corners = { new[] { b.B[0], b.B[2] }, new[] { b.B[3], b.B[2] }, new[] { b.B[0], b.B[5] }, new[] { b.B[3], b.B[5] } };
            foreach (int[] c in corners)
            {
                p.Set(c[0], b.B[1], c[1]);
                if (ba.GetChunkAtBlockPos(p) == null)
                {
                    b.Scanned = Now();                  // not loaded: the next look in Every seconds
                    return false;
                }
            }
            var palette = new List<string> { "air" };
            var index = new Dictionary<string, int> { ["air"] = 0 };
            var cells = new int[b.W * b.H * b.D];
            int n = 0, blocks = 0;
            ulong hash = 1469598103934665603UL;
            for (int y = b.B[1]; y <= b.B[4]; y++)
            {
                for (int z = b.B[2]; z <= b.B[5]; z++)
                {
                    for (int x = b.B[0]; x <= b.B[3]; x++)
                    {
                        p.Set(x, y, z);
                        Block bl = ba.GetBlock(p, BlockLayersAccess.Solid);
                        string code = bl == null || bl.Id == 0 || bl.Code == null ? "air" : bl.Code.ToShortString();
                        int i;
                        if (!index.TryGetValue(code, out i))
                        {
                            i = palette.Count;
                            palette.Add(code);
                            index[code] = i;
                        }
                        if (i != 0) blocks++;
                        cells[n++] = i;
                        foreach (char ch in code) hash = (hash ^ ch) * 1099511628211UL;
                        hash = (hash ^ 0x2C) * 1099511628211UL;
                    }
                }
            }
            // Built blocks just outside: the walls and the roof one block round, and the ground layer under the box.
            int spill = 0;
            var spilled = new JArray();
            for (int y = b.B[1]; y <= b.B[4] + 1; y++)
            {
                for (int z = b.B[2] - 1; z <= b.B[5] + 1; z++)
                {
                    for (int x = b.B[0] - 1; x <= b.B[3] + 1; x++)
                    {
                        bool inside = x >= b.B[0] && x <= b.B[3] && z >= b.B[2] && z <= b.B[5] && y <= b.B[4];
                        if (inside) continue;
                        p.Set(x, y, z);
                        Block bl = ba.GetBlock(p, BlockLayersAccess.Solid);
                        if (bl == null || bl.Id == 0 || bl.Code == null) continue;
                        string code = bl.Code.ToShortString();
                        if (!IsBuilt(code)) continue;
                        spill++;
                        if (spilled.Count < 16) spilled.Add(new JArray(x, y, z, code));
                    }
                }
            }
            string h = hash.ToString("x16");
            double now = Now();
            if (b.Hash != null && b.Hash != h)
            {
                // How many cells changed since the last look (all of them when the box itself changed).
                // A new or resized box has nothing to compare with: changed then, but by no known number of cells.
                int diff = 0;
                if (b.Cells != null && b.Cells.Length == cells.Length && b.Palette != null)
                {
                    for (int k = 0; k < cells.Length; k++) if (b.Palette[b.Cells[k]] != palette[cells[k]]) diff++;
                }
                if (diff > 0 || b.Cells == null)
                {
                    b.Changed = now;
                    b.Diff = diff;
                }
            }
            else if (b.Hash == null) b.Changed = now;
            b.Hash = h;
            b.Cells = cells;
            b.Palette = palette;
            b.Blocks = blocks;
            b.Spill = spill;
            b.Scanned = now;
            dirty = true;
            JObject snap = b.ToJson();
            snap["palette"] = JArray.FromObject(palette);
            snap["cells"] = JArray.FromObject(cells);
            snap["spilled"] = spilled;
            Write(Path.Combine(dir, b.Id + ".json"), snap);
            return true;
        }

        /// <summary>Built bottom slabs within a registered bench near a fire; inspect actual blocks, not old snapshots.</summary>
        internal List<BlockPos> BenchSeatsNear(Vec3d fire)
        {
            var result = new List<BlockPos>();
            var seen = new HashSet<string>();
            foreach (Box b in boxes)
            {
                if (b.Kind != "benches") continue;
                int x1 = Math.Max(b.B[0], (int)Math.Floor(fire.X) - 4), x2 = Math.Min(b.B[3], (int)Math.Floor(fire.X) + 4);
                int z1 = Math.Max(b.B[2], (int)Math.Floor(fire.Z) - 4), z2 = Math.Min(b.B[5], (int)Math.Floor(fire.Z) + 4);
                int y1 = Math.Max(b.B[1], (int)Math.Floor(fire.Y) - 1), y2 = Math.Min(b.B[4], (int)Math.Floor(fire.Y) + 1);
                for (int x = x1; x <= x2; x++) for (int z = z1; z <= z2; z++) for (int y = y1; y <= y2; y++)
                {
                    var p = new BlockPos(x, y, z, 0);
                    string code = sapi.World.BlockAccessor.GetBlock(p).Code.Path;
                    if (code.StartsWith("plankslab-") && code.Contains("-down-") && seen.Add(x + "," + y + "," + z)) result.Add(p);
                }
            }
            return result;
        }

        // ---- orders ----

        static int[] BoxOf(JObject o)
        {
            JToken t = o["box"];
            var v = new List<int>();
            if (t is JArray a) for (int i = 0; i < a.Count; i++) v.Add((int)a[i]);
            else if (t != null) foreach (string s in ((string)t).Split(',')) v.Add(int.Parse(s.Trim()));
            if (v.Count != 6) throw new TaskFail("box=x1,y1,z1,x2,y2,z2");
            return new[] { Math.Min(v[0], v[3]), Math.Min(v[1], v[4]), Math.Min(v[2], v[5]), Math.Max(v[0], v[3]), Math.Max(v[1], v[4]), Math.Max(v[2], v[5]) };
        }

        /// <summary>
        /// The smallest box round the point (a building inside a yard's box is the building), or null: for the break guard
        /// (BreakGuard.cs) — whose building a block is part of. name, owner and village of it; false when there is none.
        /// </summary>
        internal bool At(int x, int y, int z, out string name, out string owner, out string village, out string kind)
        {
            Box best = null;
            foreach (Box b in boxes)
            {
                if (x < b.B[0] || x > b.B[3] || y < b.B[1] || y > b.B[4] || z < b.B[2] || z > b.B[5]) continue;
                if (best == null || (long)b.W * b.H * b.D < (long)best.W * best.H * best.D) best = b;
            }
            name = best?.Name; owner = best?.Owner; village = best?.Village; kind = best?.Kind;
            return best != null;
        }

        Box Get(int id)
        {
            foreach (Box b in boxes) if (b.Id == id) return b;
            return null;
        }

        /// <summary>
        /// Order "box" (to the bots' list): act=add box=x1,y1,z1,x2,y2,z2 name= [owner= village= plan= kind= note=];
        /// act=set bid=N [box= name= owner= plan= ...] (a new box is looked at again at once); act=remove bid=N;
        /// act=scan [bid=N] — look now; act=list (the default). bid, not id: id is the order's own.
        /// </summary>
        internal JObject Order(JObject o)
        {
            if (!loaded) throw new TaskFail("the world is not loaded yet");
            string act = ((string)o["act"] ?? "list").ToLowerInvariant();
            switch (act)
            {
                case "add":
                case "set":
                    {
                        Box b;
                        if (act == "add")
                        {
                            b = new Box { Id = nextId++, T = Now() };
                            b.B = BoxOf(o);
                            boxes.Add(b);
                        }
                        else
                        {
                            b = Get((int?)o["bid"] ?? 0);
                            if (b == null) throw new TaskFail("no box " + o["bid"]);
                            if (o["box"] != null)
                            {
                                int[] nb = BoxOf(o);
                                bool resized = nb[0] != b.B[0] || nb[1] != b.B[1] || nb[2] != b.B[2] || nb[3] != b.B[3] || nb[4] != b.B[4] || nb[5] != b.B[5];
                                b.B = nb;
                                if (resized) { b.Cells = null; b.Palette = null; b.Hash = null; }
                            }
                        }
                        if ((long)b.W * b.H * b.D > MaxCells) { if (act == "add") boxes.Remove(b); throw new TaskFail("a box of " + b.W + "×" + b.H + "×" + b.D + " is too big (" + MaxCells + " cells at most)"); }
                        foreach (string f in new[] { "name", "owner", "village", "plan", "kind", "note" })
                        {
                            if (o[f] == null) continue;
                            string v = (string)o[f];
                            if (f == "name") b.Name = v;
                            else if (f == "owner") b.Owner = v;
                            else if (f == "village") b.Village = v;
                            else if (f == "plan") b.Plan = v;
                            else if (f == "kind") b.Kind = v;
                            else b.Note = v;
                        }
                        Scan(b);
                        WriteList();
                        return new JObject { ["msg"] = (act == "add" ? "box " : "box set ") + b.Id + ": " + b.W + "×" + b.H + "×" + b.D + ", " + b.Blocks + " blocks", ["box"] = b.ToJson() };
                    }
                case "remove":
                    {
                        Box b = Get((int?)o["bid"] ?? 0);
                        if (b == null) throw new TaskFail("no box " + o["bid"]);
                        boxes.Remove(b);
                        try { File.Delete(Path.Combine(dir, b.Id + ".json")); } catch { }
                        WriteList();
                        return new JObject { ["msg"] = "box " + b.Id + " removed" };
                    }
                case "scan":
                    {
                        int done = 0;
                        foreach (Box b in boxes.ToArray())
                        {
                            if (o["bid"] != null && b.Id != (int)o["bid"]) continue;
                            if (Scan(b)) done++;
                        }
                        WriteList();
                        return new JObject { ["msg"] = "looked at " + done + " box(es)" };
                    }
                default:
                    return new JObject { ["msg"] = boxes.Count + " box(es)", ["boxes"] = Json(false)["boxes"] };
            }
        }
    }
}
