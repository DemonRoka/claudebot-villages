using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.Datastructures;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// What a village needs between its houses: knowing what lies in its stores (stock), roads (road), and words on
    /// signs, signposts and labelled chests (sign). The decisions — where the store is, where the road runs, what the sign
    /// says — are Claude's; the mod counts, lays and writes.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        // ---- stock: what the stores hold ----

        /// <summary>
        /// Order "stock" [М]: what lies in the containers and the piles on the floor within r of a point (default the bot,
        /// 16 m, 8 up and down) or in a box. By item, most first; with where it lies. what= narrows it to matching items.
        /// </summary>
        string StockOrder(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var places = new List<BlockPos>();
            int[] box = BoxArg(o, "box");
            if (box != null)
            {
                long cells = (long)(box[3] - box[0] + 1) * (box[4] - box[1] + 1) * (box[5] - box[2] + 1);
                if (cells > 65536) throw new TaskFail("box of at most 65536 cells");
                var p = new BlockPos(0, 0, 0, 0);
                for (int x = box[0]; x <= box[3]; x++)
                    for (int y = box[1]; y <= box[4]; y++)
                        for (int z = box[2]; z <= box[5]; z++)
                        {
                            p.Set(x, y, z);
                            if (ba.GetBlockEntity(p) != null) places.Add(p.Copy());
                        }
            }
            else
            {
                Vec3d around = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot != null ? bot.ServerPos.XYZ : lastPos;
                if (around == null) throw new TaskFail("where? x= z= or pos= (the bot is not in the world)");
                int r = Math.Min(48, (int?)o["r"] ?? 16);
                int vr = Math.Min(16, (int?)o["vr"] ?? 8);
                var p = new BlockPos(0, 0, 0, 0);
                int cx = (int)Math.Floor(around.X), cy = (int)Math.Floor(around.Y), cz = (int)Math.Floor(around.Z);
                for (int x = cx - r; x <= cx + r; x++)
                    for (int z = cz - r; z <= cz + r; z++)
                        for (int y = cy - vr; y <= cy + vr; y++)
                        {
                            p.Set(x, y, z);
                            if (ba.GetBlockEntity(p) != null) places.Add(p.Copy());
                        }
            }
            System.Func<ItemStack, bool> match = o["what"] != null ? Matcher((string)o["what"]) : null;
            var total = new Dictionary<string, int>();
            var where = new Dictionary<string, List<string>>();
            int stores = 0, empty = 0;
            foreach (BlockPos p in places)
            {
                BlockEntity be = ba.GetBlockEntity(p);
                IInventory inv = StockInventory(be);
                if (inv == null) continue;
                stores++;
                bool any = false;
                var here = new Dictionary<string, int>();
                for (int i = 0; i < inv.Count; i++)
                {
                    ItemSlot s = inv[i];
                    if (s == null || s.Empty) continue;
                    any = true;
                    if (match != null && !match(s.Itemstack)) continue;
                    string code = CodeOf(s.Itemstack);
                    here[code] = (here.TryGetValue(code, out int h) ? h : 0) + s.StackSize;
                }
                if (!any) empty++;
                foreach (var kv in here)
                {
                    total[kv.Key] = (total.TryGetValue(kv.Key, out int t) ? t : 0) + kv.Value;
                    if (!where.ContainsKey(kv.Key)) where[kv.Key] = new List<string>();
                    if (where[kv.Key].Count < 4) where[kv.Key].Add(StoreName(be) + " " + P(p));
                }
            }
            if (stores == 0) return "no stores there (chests, crates, baskets, vessels, piles)";
            var sorted = new List<KeyValuePair<string, int>>();
            foreach (var kv in total) sorted.Add(kv);
            sorted.Sort((x, y) => y.Value.CompareTo(x.Value));
            var parts = new List<string>();
            for (int i = 0; i < Math.Min(40, sorted.Count); i++)
            {
                var kv = sorted[i];
                parts.Add(kv.Key + " x" + kv.Value + " (" + string.Join(", ", where[kv.Key]) + (where[kv.Key].Count >= 4 ? "…" : "") + ")");
            }
            return stores + " stores, " + empty + " empty" + (parts.Count == 0 ? "; nothing" + (match != null ? " like " + (string)o["what"] : "") : "; " + string.Join("; ", parts))
                + (total.Count > 40 ? "; and " + (total.Count - 40) + " kinds more" : "");
        }

        /// <summary>The inventory of a store: a container (not a barrel, pot or bucket in use) or a pile on the floor.</summary>
        IInventory StockInventory(BlockEntity be)
        {
            if (be == null) return null;
            if (be is BlockEntityGroundStorage gs) return LeaningSpot(be) ? null : gs.Inventory;
            if (!IsStore(be)) return null;
            return (be as BlockEntityContainer)?.Inventory;
        }

        /// <summary>A container meant for keeping things: chests, crates, baskets, vessels (not barrels, crocks, buckets, querns...).</summary>
        static bool IsStore(BlockEntity be)
        {
            if (!(be is BlockEntityContainer)) return false;
            string n = be.GetType().Name;
            return be is BlockEntityGenericTypedContainer || be is BlockEntityCrate || n.Contains("Chest") || n.Contains("Basket")
                || n.Contains("StorageVessel") || n.Contains("Trunk");
        }

        static string StoreName(BlockEntity be)
        {
            if (be is BlockEntityGroundStorage) return "pile";
            if (be is BlockEntityCrate) return "crate";
            string path = be.Block?.Code?.Path ?? "store";
            int k = path.IndexOf('-');
            return k > 0 ? path.Substring(0, k) : path;
        }

        // ---- signs ----

        /// <summary>
        /// Order "sign": words on a sign, a signpost or a labelled chest at pos= (put there first with what= if it is not
        /// there: sign-ground-north, sign-wall-east, signpost...). text= for a sign or chest; for a signpost the arrows
        /// as dirs={"n":"Склад","e":"Поле",...} (n ne e se s sw w nw).
        /// </summary>
        IEnumerable<object> SignSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d v = TargetOf(o);
            var pos = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
            string why = WorkBlocked(pos, ForPlayer(o));
            if (why != null) throw new TaskFail(why);
            BlockEntity be = ba.GetBlockEntity(pos);
            if (!Writable(be))
            {
                string what = (string)o["what"];
                if (string.IsNullOrEmpty(what)) throw new TaskFail("no sign at " + P(pos) + ": what=sign-ground-north (or signpost, sign-wall-east...) to put one there");
                Block b = sapi.World.GetBlock(new AssetLocation(what.Contains(":") ? what : "game:" + what));
                if (b == null) throw new TaskFail("no such block: " + what);
                Block cur = ba.GetBlock(pos);
                if (cur.Id != 0 && cur.Replaceable < 6000) throw new TaskFail(P(pos) + " is taken by " + cur.Code.ToShortString());
                System.Func<ItemStack, bool> match = st => st != null && (st.Collectible == b || CodeOf(st).StartsWith(b.Code.ToShortString().Split('-')[0] + "-"));
                if (CountCarried(match) == 0)
                {
                    var got = new int[1];
                    foreach (object s in GatherSome(match, 1, got)) yield return s;
                    if (CountCarried(match) == 0) throw new TaskFail("I have no " + what + " (a sign: 2 planks + a stick; a signpost: a plank + 2 sticks)");
                }
                foreach (object s in Approach(pos)) yield return s;
                Equip(match);
                FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5));
                PlayAnim("interactstatic");
                yield return 0.4;
                StopAnim("interactstatic");
                ba.SetBlock(b.BlockId, pos);
                TakeOut(match, 1);
                be = ba.GetBlockEntity(pos);
                if (!Writable(be)) throw new TaskFail("the " + what + " at " + P(pos) + " takes no words");
                // A sign on a post turns in steps of 45°: its words to the one who put it there (or angle= degrees).
                if (be is BlockEntitySign sg && b.Code.Path.Contains("ground"))
                {
                    double ang = o["angle"] != null ? (double)o["angle"] * Math.PI / 180
                        : Math.Atan2(bot.ServerPos.X - (pos.X + 0.5), bot.ServerPos.Z - (pos.Z + 0.5));
                    sg.MeshAngleRad = (float)(Math.Round(ang / (Math.PI / 4)) * (Math.PI / 4));
                }
            }
            else
            {
                foreach (object s in Approach(pos)) yield return s;
                FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5));
                PlayAnim("interactstatic");
                yield return 0.6;
                StopAnim("interactstatic");
            }
            var tree = new TreeAttribute();
            be.ToTreeAttributes(tree);
            tree.SetInt("color", ColorUtil.BlackArgb);
            if (be is BlockEntitySignPost)
            {
                var dirs = o["dirs"] as JObject;
                if (dirs == null) throw new TaskFail("a signpost takes dirs={\"n\":\"Склад\",\"e\":\"Поле\"} (n ne e se s sw w nw)");
                string[] keys = { "n", "ne", "e", "se", "s", "sw", "w", "nw" };
                for (int i = 0; i < 8; i++) tree.SetString("text" + i, (string)dirs[keys[i]] ?? "");
            }
            else
            {
                string text = (string)o["text"];
                if (text == null) throw new TaskFail("text= the words (\\n for a new line)");
                tree.SetString("text", text.Replace("\\n", "\n"));
            }
            be.FromTreeAttributes(tree, sapi.World);
            be.MarkDirty(true);
            job.Status = "wrote on the " + be.Block.Code.ToShortString() + " at " + P(pos);
        }

        static bool Writable(BlockEntity be) => be is BlockEntitySign || be is BlockEntitySignPost || be is BlockEntityLabeledChest;

        /// <summary>Within arm's reach of a block (as near as a way goes).</summary>
        IEnumerable<object> Approach(BlockPos pos)
        {
            var c = new Vec3d(pos.X + 0.5, pos.Y, pos.Z + 0.5);
            if (bot.ServerPos.XYZ.DistanceTo(c) <= 3.5) yield break;
            IEnumerator<object> walk = WalkTo(c, 2.5, 30).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!walk.MoveNext()) break;
                }
                catch (TaskFail)
                {
                    break;
                }
                yield return walk.Current;
            }
            if (bot.ServerPos.XYZ.DistanceTo(c) > 5) throw new TaskFail("could not get to " + P(pos));
        }

        // ---- roads ----

        JArray RoadBuildings()
        {
            string path = Path.Combine(GamePaths.DataPath, "claudebots", "buildings.json");
            if (!File.Exists(path)) return new JArray();
            try { return JObject.Parse(File.ReadAllText(path))["boxes"] as JArray ?? new JArray(); }
            catch (Exception) { throw new TaskFail("cannot read the building map safely; road not started"); }
        }

        /// <summary>
        /// A block of an ancient ruin: inside a ruin the world generator placed and recorded in its map region (14.10 road
        /// 607 stood a day on a surface ruin's cobblestone floor, refused as «built ground», and a straight road had no way
        /// round). What lies there is the old world's, not anybody's work. A structure on a region's edge is recorded in
        /// one region only, so the neighbours within 32 blocks are looked at too.
        /// </summary>
        bool InAncientRuin(int x, int y, int z)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int size = ba.RegionSize;
            var done = new HashSet<long>();
            var prop = typeof(IMapRegion).GetProperty("GeneratedStructures");
            foreach (int dx in new[] { -32, 0, 32 })
                foreach (int dz in new[] { -32, 0, 32 })
                {
                    int rx = (x + dx) / size, rz = (z + dz) / size;
                    if (!done.Add(((long)rz << 32) | (uint)rx)) continue;
                    IMapRegion region = ba.GetMapRegion(rx, rz);
                    var list = region == null || prop == null ? null : prop.GetValue(region) as System.Collections.IEnumerable;
                    if (list == null) continue;
                    foreach (object o in list)
                    {
                        var gs = o as GeneratedStructure;
                        if (gs == null || gs.Location == null || gs.Code == null) continue;
                        if (gs.Code.IndexOf("ruin", StringComparison.OrdinalIgnoreCase) >= 0 && gs.Location.ContainsOrTouches(x, y, z))
                            return true;
                    }
                }
            return false;
        }

        void CheckRoadColumn(int x, int z, JArray buildings, char kind, int groundY)
        {
            foreach (JObject entry in buildings)
            {
                string entryKind = (string)entry["kind"];
                if (entryKind == "road" || entryKind == "path" || entryKind == "takedown") continue;
                var b = entry["box"] as JArray;
                if (b == null || b.Count < 6) continue;
                if (x >= (int)b[0] && x <= (int)b[3] && z >= (int)b[2] && z <= (int)b[5])
                    throw new TaskFail("road intersects building " + ((string)entry["name"] ?? "footprint") + " at " + x + "," + z + "; route around it");
            }
            // Also protect unregistered structures and cultivated ground. Never place road blocks on a roof,
            // in a window, above a bed or on a firepit merely because the target cell itself is air.
            Block ground = sapi.World.BlockAccessor.GetBlock(new BlockPos(x, groundY, z, 0), BlockLayersAccess.Solid);
            string code = ground.Code == null ? "" : ground.Code.Path;
            // An ancient ruin's floor or rubble (stone, brick, wood) is ground like any other; its chests and vessels are not.
            bool ruin = (kind == 'B' || kind == '#') && InAncientRuin(x, groundY, z);
            // On a vector road's own corridor cobblestone is that road's fill of before (15.10 road 607, section 19: the old
            // grade's cobblestone under the new line, «road would cover built or cultivated ground cobblestone-claystone»).
            bool ownCobble = roadVector && code.StartsWith("cobblestone-");
            if (!ruin && !ownCobble && !RoadOwnFill(x, groundY, z) && (kind == 'B' || kind == 'C' || kind == 'A' || kind == 'H' || kind == 'F' || kind == 'f' || kind == 'c'
                || (kind == '#' && !code.StartsWith("rock-") && !code.StartsWith("ore-") && !code.StartsWith("stonepath"))))
                throw new TaskFail("road would cover built or cultivated ground " + code + " at " + x + "," + z + "; route around it");
            // Thatch roofs are Plant material and Classify skips them. Check overhead structures as well,
            // including an unregistered hut whose otherwise empty interior has a natural soil floor.
            int top = Math.Min(groundY + 64, sapi.World.BlockAccessor.GetRainMapHeightAt(x, z) + 2);
            for (int y = groundY + 1; y <= top; y++)
            {
                Block above = sapi.World.BlockAccessor.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Solid);
                string ac = above.Code == null ? "" : above.Code.Path;
                if (ac.StartsWith("slantedroofing") || ac.StartsWith("log-placed-") || ac.StartsWith("planks")
                    || ac.StartsWith("door-") || ac.StartsWith("bed-") || ac.StartsWith("wattle") || ac.StartsWith("woodenfence")
                    || ac.StartsWith("cobblestone") || ac.StartsWith("stonebricks") || ac.StartsWith("supportbeam")
                    || ac.StartsWith("chiseledblock") || ac.StartsWith("glass") || ac.StartsWith("window"))
                {
                    // A ruin's wall over the way is cut like rock (RoadCutWhy), unless it keeps things.
                    if (InAncientRuin(x, y, z) && sapi.World.BlockAccessor.GetBlockEntity(new BlockPos(x, y, z, 0)) == null) continue;
                    throw new TaskFail("road would enter a structure below " + ac + " at " + x + "," + z + "; route around it");
                }
            }
        }

        /// <summary>
        /// Where a road block would go in a column of natural ground (in place of soil, sand, gravel; on top of rock), or
        /// int.MinValue for anything else (water, a tree, a building, a field, not loaded): what a road beside it compares
        /// itself with to know a hole.
        /// </summary>
        int RoadLevel(int x, int z)
        {
            int gy;
            char kind = Classify(x, z, out gy);
            switch (kind)
            {
                case 's':
                case 'g':
                case ',':
                case ':':
                case '\'':
                    return gy;
                case '#':
                    // Rock, not a stone wall or a paving someone laid.
                    string code = sapi.World.BlockAccessor.GetBlock(new BlockPos(x, gy, z, 0), BlockLayersAccess.Solid).Code?.Path ?? "";
                    return code.StartsWith("rock-") || code.StartsWith("ore-") || code.StartsWith("crackedrock-") ? gy + 1 : int.MinValue;
            }
            return int.MinValue;
        }

        /// <summary>
        /// Order "road": path=[[x,z],[x,z],...] (a line through the points), width=2, what=stonepath-free. The road goes
        /// in place of the top block of the ground (grass and soil come out, and the soil makes the next paths); where the
        /// ground is rock or built, on top of it; no road over water or up a step of more than one block. light= (a code:
        /// lantern-small-up, torch-basic-lit-up, oillamp-...-up) every= cells (12) on a post= (log-placed-oak-ud) at the
        /// road's side. The work is a build of those cells (the same fetching of materials from the bag, ground, chests).
        /// </summary>
        IEnumerable<object> RoadSkill(JObject o)
        {
            var pts = o["path"] as JArray;
            if (pts == null || pts.Count < 2) throw new TaskFail("path=[[x,z],[x,z],...]: at least two points");
            string what = (string)o["what"] ?? "stonepath-free";
            int width = Math.Max(1, Math.Min(5, (int?)o["width"] ?? 2));
            string light = (string)o["light"];
            string post = (string)o["post"] ?? "log-placed-oak-ud";
            int every = Math.Max(4, (int?)o["every"] ?? 12);
            JArray buildings = RoadBuildings();
            var cells = new JArray();
            var seen = new HashSet<long>();
            var notes = new List<string>();
            int step = 0, prevY = int.MinValue, lightSide = 1, holes = 0;
            for (int i = 1; i < pts.Count; i++)
            {
                var a = pts[i - 1] as JArray;
                var b = pts[i] as JArray;
                if (a == null || b == null || a.Count < 2 || b.Count < 2) throw new TaskFail("path=[[x,z],[x,z],...]");
                double ax = (double)a[0] + 0.5, az = (double)a[a.Count - 1] + 0.5, bx = (double)b[0] + 0.5, bz = (double)b[b.Count - 1] + 0.5;
                double len = Math.Sqrt((bx - ax) * (bx - ax) + (bz - az) * (bz - az));
                if (len < 0.001) continue; // repeated waypoints must not produce NaN coordinates and a road at 0,0
                if (len > 256) throw new TaskFail("a stretch of at most 256 blocks between points");
                int n = Math.Max(1, (int)Math.Ceiling(len / 0.5));
                double dx = (bx - ax) / len, dz = (bz - az) / len;
                // Across the road: the side of the line the cells of its width go to.
                double px = -dz, pz = dx;
                for (int k = 0; k <= n; k++)
                {
                    double t = (double)k / n;
                    double cx = ax + (bx - ax) * t, cz = az + (bz - az) * t;
                    int gy0 = int.MinValue;
                    // The ground just outside the road on either side: a road cell lower than both is a hole (one an earlier
                    // road dug and had nothing to fill, 12.10) — filled up to the ground, not dug deeper.
                    double offL = -Math.Floor((width - 1) / 2.0) - 1, offR = width - Math.Floor((width - 1) / 2.0);
                    int sideL = RoadLevel((int)Math.Floor(cx + px * offL), (int)Math.Floor(cz + pz * offL));
                    int sideR = RoadLevel((int)Math.Floor(cx + px * offR), (int)Math.Floor(cz + pz * offR));
                    for (int w = 0; w < width; w++)
                    {
                        // Whole cells across the line (the given cell, then to the right of the way and the left by turns):
                        // offsets from the middle of a cell never land on a cell's edge.
                        double off = w - Math.Floor((width - 1) / 2.0);
                        int x = (int)Math.Floor(cx + px * off), z = (int)Math.Floor(cz + pz * off);
                        long key = ((long)x << 32) ^ (uint)z;
                        if (!seen.Add(key)) continue;
                        int gy;
                        char kind = Classify(x, z, out gy);
                        CheckRoadColumn(x, z, buildings, kind, gy);
                        if (kind == '~' || kind == 'L')
                        {
                            throw new TaskFail("road crosses water at " + x + "," + z + "; choose a dry route or build a bridge first");
                        }
                        if (kind == 'T' || kind == '?')
                        {
                            throw new TaskFail("road blocked by " + (kind == 'T' ? "a tree" : "unloaded ground") + " at " + x + "," + z);
                        }
                        // In place of soil, sand, gravel and the like; on top of rock and of what is built.
                        int y = kind == '#' || kind == 'B' || kind == 'C' || kind == 'A' || kind == 'H' || kind == 'F' ? gy + 1 : gy;
                        // A hole in the road (the ground on both sides higher, by two at most): filled from its bottom up, the
                        // road on top level with the ground; the bottom block stays.
                        int level = Math.Min(sideL, sideR);
                        if (sideL != int.MinValue && sideR != int.MinValue && level > y && level - y <= 2)
                        {
                            // "fill": any solid ground there will do (gravel that slid in, a block the bot climbed out on).
                            for (int fy = gy + 1; fy < level; fy++) cells.Add(new JArray(x, fy, z, what, "fill"));
                            holes++;
                            y = level;
                        }
                        if (w == 0 || gy0 == int.MinValue) gy0 = y;
                        // A road block of another kind there already (a stone path where packed earth goes) is road: left as
                        // it is. Kept in the plan, it was "not mine to fill" for ever, and the road never counted as done.
                        string atCode = sapi.World.BlockAccessor.GetBlock(new BlockPos(x, y, z, 0), BlockLayersAccess.Solid).Code?.Path ?? "";
                        if (atCode != what && (atCode.StartsWith("stonepath") || atCode.StartsWith("packeddirt"))) continue;
                        cells.Add(new JArray(x, y, z, what));
                    }
                    if (gy0 != int.MinValue)
                    {
                        if (prevY != int.MinValue && Math.Abs(gy0 - prevY) > 1)
                            throw new TaskFail("road needs stairs or a ramp near " + (int)cx + "," + (int)cz + "; no road blocks placed");
                        prevY = gy0;
                    }
                    // A light at the side every so many cells along the road.
                    if (light != null && k % 2 == 0)
                    {
                        if (++step % every == 0)
                        {
                            double off = ((width - 1) / 2.0 + 1) * lightSide;
                            lightSide = -lightSide;
                            int x = (int)Math.Floor(cx + px * off), z = (int)Math.Floor(cz + pz * off);
                            int gy;
                            char kind = Classify(x, z, out gy);
                            CheckRoadColumn(x, z, buildings, kind, gy);
                            if (kind != '~' && kind != 'L' && kind != 'T' && kind != '?')
                            {
                                cells.Add(new JArray(x, gy + 1, z, post));
                                cells.Add(new JArray(x, gy + 2, z, light));
                            }
                        }
                    }
                }
            }
            if (holes > 0) notes.Add(holes + (holes == 1 ? " hole" : " holes") + " in the road filled up to the ground");
            if (cells.Count == 0) throw new TaskFail("no cells for a road there" + (notes.Count > 0 ? ": " + string.Join("; ", notes) : ""));
            if (cells.Count > 4096) throw new TaskFail("a road of " + cells.Count + " cells: at most 4096 at a time, lay it in parts");
            if (notes.Count > 0) Progress("road notes: " + string.Join("; ", notes));
            // Leaves hanging low over the road (a birch's lowest branches on the ground, 12.10): cut away first, as a player
            // clears the way — under them the road's cells could not be seen to dig («can't see it from where I stand»).
            var leaves = new JArray();
            foreach (JToken t in cells)
            {
                BlockPos c = CellOf(t);
                for (int up = 1; up <= 2; up++)
                {
                    Block b = sapi.World.BlockAccessor.GetBlock(c.UpCopy(up), BlockLayersAccess.Solid);
                    if (b.BlockMaterial == EnumBlockMaterial.Leaves) leaves.Add(new JArray(c.X, c.Y + up, c.Z));
                }
            }
            if (leaves.Count > 0)
            {
                Progress("cutting away " + leaves.Count + " leaves over the road first");
                IEnumerator<object> cut = DigSkill(new JObject { ["cells"] = leaves, ["only"] = "leaves", ["pickup"] = true }).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!cut.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return cut.Current;
                }
            }
            var dugForSoil = new List<BlockPos>();
            bool pathBlock = what == "stonepath-free" || what == "packeddirt";
            string failed = null, receipt = "";
            // By rounds: road blocks made of the bag's soil (and of the soil the road's own cells give as they are dug out),
            // laid, and again while that makes more (12.10: each road run stopped after 6 cells with soil for more in the bag).
            for (int round = 0; round < 8; round++)
            {
                if (pathBlock)
                {
                    foreach (object s in PathBlocks(cells, what, dugForSoil)) yield return s;
                    if (round > 0 && CountCarried(st => st.Collectible.Code.Path == what) == 0) break;
                }
                // The cells dug for their soil go first: their blocks were made of it, and one left for later stayed a hole
                // when the blocks ran out on the way (12.10: 24 dug, 24 laid elsewhere along the road, the dug ones open).
                if (dugForSoil.Count > 0)
                {
                    var first = new HashSet<long>();
                    foreach (BlockPos d in dugForSoil) first.Add(Key(d));
                    var ordered = new JArray();
                    foreach (JToken t in cells) if (first.Contains(Key(CellOf(t)))) ordered.Add(t);
                    foreach (JToken t in cells) if (!first.Contains(Key(CellOf(t)))) ordered.Add(t);
                    cells = ordered;
                }
                var build = new JObject { ["cells"] = cells, ["replace"] = true, ["beside"] = true, ["only"] = o["only"] ?? "soil|grass|sand|gravel|forestfloor|tallgrass|fern|flower|snow|loose", ["for"] = o["for"] };
                failed = null;
                IEnumerator<object> lay = PlaceSkill(build).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!lay.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        failed = f.Message;
                        break;
                    }
                    yield return lay.Current;
                }
                receipt = failed ?? job.Status ?? "";
                if (failed != null || !pathBlock || !receipt.Contains("ran out of " + what) || receipt.StartsWith("placed 0 of")) break;
            }
            // A cell dug for its soil and still open (no block came for it): its soil back in, the ground as it was.
            var back = new int[1];
            foreach (object s in SoilBack(dugForSoil, back)) yield return s;
            string after = (back[0] > 0 ? "; put the soil back into " + back[0] + " dug " + (back[0] == 1 ? "cell" : "cells") + " that got no road block" : "")
                + (notes.Count > 0 ? "; road notes: " + string.Join("; ", notes) : "");
            if (failed != null) throw new TaskFail(failed + after);
            job.Status = receipt + after;
        }

        static int FillRank(string code) => code.StartsWith("soil-") ? 0 : code == "packeddirt" ? 1 : code.StartsWith("gravel-") ? 2 : 3;

        static BlockPos CellOf(JToken t)
        {
            var c = (JArray)t;
            return new BlockPos((int)c[0], (int)c[1], (int)c[2], 0);
        }

        /// <summary>
        /// The road's cells dug for soil and left open: filled again from the bag — soil first, then gravel, sand or packed
        /// earth (what digging the road gave) — as a player puts back what he dug when the paving stops. back[0]: how many.
        /// </summary>
        IEnumerable<object> SoilBack(List<BlockPos> dug, int[] back)
        {
            if (dug.Count == 0) yield break;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<ItemStack, bool> isSoil = st => st.Block != null && (st.Collectible.Code.Path.StartsWith("soil-")
                || st.Collectible.Code.Path.StartsWith("gravel-") || st.Collectible.Code.Path.StartsWith("sand-") || st.Collectible.Code.Path == "packeddirt");
            var open = new List<BlockPos>();
            foreach (BlockPos d in dug)
            {
                if (ba.GetBlock(d, BlockLayersAccess.Solid).Id == 0) open.Add(d);
            }
            if (open.Count == 0) yield break;
            // As many cells as there is soil, each with a soil the bag holds (they may be of several kinds).
            var counts = new Dictionary<string, int>();
            var slots = new List<ItemSlot> { bot.RightHandItemSlot, bot.LeftHandItemSlot };
            for (int i = 0; i < bag.Count; i++) slots.Add(bag[i]);
            foreach (ItemSlot s in slots)
            {
                if (s == null || s.Empty || !isSoil(s.Itemstack)) continue;
                string code = s.Itemstack.Collectible.Code.Path;
                counts[code] = (counts.TryGetValue(code, out int had) ? had : 0) + s.StackSize;
            }
            var cells = new JArray();
            var order = new List<string>(counts.Keys);
            order.Sort((a, b) => FillRank(a).CompareTo(FillRank(b)));
            foreach (BlockPos d in open)
            {
                string code = null;
                foreach (string k in order) if (counts[k] > 0) { code = k; break; }
                if (code == null) break;
                counts[code]--;
                cells.Add(new JArray(d.X, d.Y, d.Z, code));
            }
            if (cells.Count == 0)
            {
                Progress(open.Count + " dug cells of the road stay open: no soil left in my bag to put back");
                yield break;
            }
            Progress("putting soil back into " + cells.Count + " dug cells of the road");
            string status = job.Status;
            IEnumerator<object> lay = PlaceSkill(new JObject { ["cells"] = cells }).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!lay.MoveNext()) break;
                }
                catch (TaskFail)
                {
                    break;
                }
                yield return lay.Current;
            }
            job.Status = status;
            foreach (BlockPos d in open)
            {
                if (ba.GetBlock(d, BlockLayersAccess.Solid).Id != 0) back[0]++;
            }
        }

        /// <summary>
        /// Road blocks short (a stone path: 4 stones and a soil a block; packed earth: 6 soil make 6), made as a player
        /// lays a path: the soil comes from the road's own cells, dug first (they take the blocks after), the stones from
        /// the bag; as many as there is for (the rest of the road waits for more).
        /// </summary>
        IEnumerable<object> PathBlocks(JArray cells, string what, List<BlockPos> dugOut)
        {
            bool dirt = what == "packeddirt";
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<ItemStack, bool> isPath = st => st.Collectible.Code.Path == what;
            System.Func<ItemStack, bool> isStone = st => st.Collectible.Code.Path.StartsWith("stone-");
            // Bare soil (the recipes take soil without grass: what digging gives).
            System.Func<ItemStack, bool> isSoil = st => st.Collectible.Code.Path.StartsWith("soil-") && st.Collectible.Code.Path.EndsWith("-none");
            // Cells that hold the road block already need none.
            int laid = 0;
            foreach (JToken t in cells)
            {
                Block there = ba.GetBlock(CellOf(t), BlockLayersAccess.Solid);
                if (there.Code != null && Bare(there).Code.Path == what) laid++;           // stonepath-snow in winter is laid too
                else if (((JArray)t).Count > 4 && there.Id != 0 && there.Replaceable < 6000) laid++;     // a hole's fill: any ground
            }
            int lack = cells.Count - laid - CountCarried(isPath);
            int make = dirt ? lack : Math.Min(lack, CountCarried(isStone) / 4);
            if (make <= 0) yield break;
            int soil = CountCarried(isSoil);
            if (soil < make || dirt)
            {
                var dig = new JArray();
                foreach (JToken t in cells)
                {
                    var c = (JArray)t;
                    if (c.Count > 4) continue;                  // a hole's fill stays
                    if (Occupied(CellOf(c).UpCopy())) continue;    // not from under someone's feet: the cells dug must give the soil
                    Block b = ba.GetBlock(new BlockPos((int)c[0], (int)c[1], (int)c[2], 0), BlockLayersAccess.Solid);
                    // Soil and forest floor (it gives soil too).
                    if (b != null && b.Code != null && (b.Code.Path.StartsWith("soil-") || b.Code.Path.StartsWith("forestfloor"))) dig.Add(new JArray((int)c[0], (int)c[1], (int)c[2]));
                }
                int want = Math.Max(0, Math.Min(dig.Count, make - soil));
                // Packed earth comes 6 at a time: as many cells dug as make the soil a whole number of sixes.
                if (dirt) want = Math.Max(0, (soil + Math.Min(dig.Count, Math.Max(0, make - soil))) / 6 * 6 - soil);
                while (dig.Count > want) dig.RemoveAt(dig.Count - 1);
                if (dig.Count > 0)
                {
                    Progress("digging " + dig.Count + " cells of the road first: their soil makes the road blocks");
                    string digFail = null;
                    IEnumerator<object> digging = DigSkill(new JObject { ["cells"] = dig, ["only"] = "soil|forestfloor", ["pickup"] = true }).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!digging.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            digFail = f.Message;
                            break;
                        }
                        yield return digging.Current;
                    }
                    // What got dug: those cells are filled first, or get their soil back (RoadSkill).
                    foreach (JToken t in dig)
                    {
                        BlockPos c = CellOf(t);
                        if (ba.GetBlock(c, BlockLayersAccess.Solid).Id == 0) dugOut.Add(c);
                    }
                    if (digFail != null) Progress("digging the road's soil stopped: " + Clip(digFail, 100));
                }
                soil = CountCarried(isSoil);
            }
            // Packed earth by sixes: enough for the whole road when the soil is there (10 cells left, 12 soil: 12, not 6).
            make = dirt ? Math.Min((make + 5) / 6 * 6, soil / 6 * 6) : Math.Min(make, soil);
            if (make <= 0) yield break;
            Progress("making " + make + " road blocks (" + (dirt ? "packed earth: 6 soil make 6" : "4 stones and a soil each") + ")");
            foreach (object s in CraftSkill(new JObject { ["what"] = what, ["n"] = make })) yield return s;
        }
    }
}
