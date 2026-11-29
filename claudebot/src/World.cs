using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The bot's eyes for Claude: a character map of the ground around a point, a look at one block,
    /// and a search for blocks by code. Coordinates are absolute block coordinates.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const string MapLegend = "s soil, g soil with uncut tall grass, f farmland, c crop on farmland, T tree trunk, ~ water, _ ice, ' snow, : sand, , gravel, "
            + "# stone, B built (wood/brick/glass...), C container, A anvil, H forge, F firepit, o other, @ bot, P player";

        string MapOrder(JObject o)
        {
            int x1, z1, x2, z2;
            if (o["area"] is JArray a && a.Count >= 4)
            {
                x1 = Math.Min((int)a[0], (int)a[2]); x2 = Math.Max((int)a[0], (int)a[2]);
                z1 = Math.Min((int)a[1], (int)a[3]); z2 = Math.Max((int)a[1], (int)a[3]);
            }
            else
            {
                Vec3d c = o["x"] != null || o["player"] != null || o["pos"] != null ? TargetOf(o) : (bot != null ? bot.ServerPos.XYZ : lastPos);
                if (c == null) throw new TaskFail("map around what? give x,z or area");
                int r = Math.Min(24, (int?)o["r"] ?? 10);
                x1 = (int)Math.Floor(c.X) - r; x2 = (int)Math.Floor(c.X) + r;
                z1 = (int)Math.Floor(c.Z) - r; z2 = (int)Math.Floor(c.Z) + r;
            }
            if (x2 - x1 > 63 || z2 - z1 > 63) throw new TaskFail("area too large (max 64 x 64)");
            if (LoadArea(x1, z1, x2, z2) > 0) throw new TaskFail("that area is not loaded; loading it now, ask again in a few seconds");
            int w = x2 - x1 + 1, h = z2 - z1 + 1;
            var chars = new char[h, w];
            var ys = new int[h, w];
            int ymin = int.MaxValue, ymax = int.MinValue;
            for (int z = z1; z <= z2; z++)
            {
                for (int x = x1; x <= x2; x++)
                {
                    int gy;
                    chars[z - z1, x - x1] = Classify(x, z, out gy);
                    ys[z - z1, x - x1] = gy;
                    if (gy > 0) { ymin = Math.Min(ymin, gy); ymax = Math.Max(ymax, gy); }
                }
            }
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p.Entity == null) continue;
                Mark(chars, x1, z1, w, h, p.Entity.ServerPos.XYZ, 'P');
            }
            if (bot != null) Mark(chars, x1, z1, w, h, bot.ServerPos.XYZ, '@');
            int refY = bot != null ? (int)Math.Floor(bot.ServerPos.Y) - 1 : (ymin + ymax) / 2;
            bool heights = (bool?)o["h"] ?? false;
            var sb = new StringBuilder();
            sb.Append("map: column c is x = ").Append(x1).Append(" + c, row r is z = ").Append(z1).Append(" + r (north at the top, east to the right); ground y ")
              .Append(ymin).Append("..").Append(ymax);
            if (bot != null) sb.Append(", bot at ").Append(P(bot.ServerPos.XYZ));
            sb.Append("\nlegend: ").Append(MapLegend).Append('\n');
            Ruler(sb, w);
            for (int r = 0; r < h; r++)
            {
                sb.Append(r.ToString().PadLeft(3)).Append(' ');
                for (int c = 0; c < w; c++) sb.Append(chars[r, c]);
                sb.Append('\n');
            }
            if (heights)
            {
                sb.Append("heights relative to y ").Append(refY).Append(" (the block the bot stands on): 0 same, 1-9 higher, a-i lower by 1-9, + or - beyond\n");
                Ruler(sb, w);
                for (int r = 0; r < h; r++)
                {
                    sb.Append(r.ToString().PadLeft(3)).Append(' ');
                    for (int c = 0; c < w; c++)
                    {
                        int d = ys[r, c] - refY;
                        sb.Append(ys[r, c] <= 0 ? '?' : d == 0 ? '0' : d > 9 ? '+' : d < -9 ? '-' : d > 0 ? (char)('0' + d) : (char)('a' - d - 1));
                    }
                    sb.Append('\n');
                }
            }
            return sb.ToString().TrimEnd('\n');
        }

        static void Ruler(StringBuilder sb, int w)
        {
            sb.Append("    ");
            for (int c = 0; c < w; c++) sb.Append(c % 10 == 0 ? (char)('0' + (c / 10) % 10) : ' ');
            sb.Append("\n    ");
            for (int c = 0; c < w; c++) sb.Append((char)('0' + c % 10));
            sb.Append('\n');
        }

        static void Mark(char[,] chars, int x1, int z1, int w, int h, Vec3d pos, char ch)
        {
            int c = (int)Math.Floor(pos.X) - x1, r = (int)Math.Floor(pos.Z) - z1;
            if (c >= 0 && c < w && r >= 0 && r < h) chars[r, c] = ch;
        }

        static bool IsTreeLog(Block b)
        {
            string p = b.Code == null ? "" : b.Code.Path;
            return b.BlockMaterial == EnumBlockMaterial.Wood && (p.StartsWith("log-grown") || p.StartsWith("logsection-grown") || p.StartsWith("log-resin"));
        }

        /// <summary>Ground of one column: skips air, leaves, trunks and small plants on top.</summary>
        char Classify(int x, int z, out int groundY)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int top = ba.GetRainMapHeightAt(x, z);
            var pos = new BlockPos(x, top + 2, z, 0);
            bool trunk = false, crop = false, grass = false;
            groundY = 0;
            for (int y = top + 2; y > Math.Max(1, top - 48); y--)
            {
                pos.Y = y;
                Block solid = ba.GetBlock(pos, BlockLayersAccess.Solid);
                if (solid == null || solid.Id == 0)
                {
                    Block fluid = ba.GetBlock(pos, BlockLayersAccess.Fluid);
                    if (fluid != null && fluid.Id != 0)
                    {
                        groundY = y;
                        return fluid.BlockMaterial == EnumBlockMaterial.Lava ? 'L' : '~';
                    }
                    continue;
                }
                EnumBlockMaterial mat = solid.BlockMaterial;
                string path = solid.Code == null ? "" : solid.Code.Path;
                if (mat == EnumBlockMaterial.Leaves) continue;
                if (IsTreeLog(solid)) { trunk = true; continue; }
                if (mat == EnumBlockMaterial.Plant || path.StartsWith("tallgrass") || path.StartsWith("snowlayer"))
                {
                    if (path.StartsWith("crop")) crop = true;
                    if (IsMowable(solid)) grass = true;
                    continue;
                }
                // Loose stones, flints and boulders lie on the ground, they are no ground or building (13.10 a road was
                // refused «built or cultivated ground looseflints-granite-free» and routed round a pebble).
                if (path.StartsWith("loosestones") || path.StartsWith("looseflints") || path.StartsWith("looseboulders")) continue;
                // A torch burnt out on the ground is litter, no building (15.10: road 607's last section, by the mine, was
                // «road would cover built ground torch-basic-burnedout-up» — the miner's own spent torch).
                if (path.StartsWith("torch-basic-burnedout")) continue;
                // A stick on the ground too (15.10 road 607, section 65: «road would cover built or cultivated ground
                // forestfloor-2» — the stick over the forest floor was taken for a wooden building).
                if (path.StartsWith("loosestick")) continue;
                groundY = y;
                if (trunk) return 'T';
                if (path.StartsWith("farmland")) return crop ? 'c' : 'f';
                if (path.StartsWith("soil")) return grass ? 'g' : 's';
                if (path.StartsWith("anvil")) return 'A';
                if (path.StartsWith("forge")) return 'H';
                if (path.StartsWith("firepit")) return 'F';
                if (ba.GetBlockEntity(pos) is BlockEntityContainer) return 'C';
                switch (mat)
                {
                    case EnumBlockMaterial.Sand: return ':';
                    case EnumBlockMaterial.Gravel: return ',';
                    case EnumBlockMaterial.Stone:
                    case EnumBlockMaterial.Ore: return '#';
                    case EnumBlockMaterial.Ice: return '_';
                    case EnumBlockMaterial.Snow: return '\'';
                    case EnumBlockMaterial.Soil: return 's';
                    case EnumBlockMaterial.Wood:
                    case EnumBlockMaterial.Brick:
                    case EnumBlockMaterial.Ceramic:
                    case EnumBlockMaterial.Glass:
                    case EnumBlockMaterial.Cloth:
                    case EnumBlockMaterial.Metal: return 'B';
                }
                return 'o';
            }
            return '?';
        }

        /// <summary>What is at one block (and in it, for containers).</summary>
        string InspectOrder(JObject o)
        {
            Vec3d v = TargetOf(o);
            var pos = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var sb = new StringBuilder();
            Vec3d me = bot != null ? bot.ServerPos.XYZ : lastPos;
            for (int dy = 1; dy >= -1; dy--)
            {
                BlockPos p = pos.AddCopy(0, dy, 0);
                // A place not loaded reads as air (17.10 19:46, e177: Михаил «the crate is gone: inspect shows air» of a
                // trunk full of firewood 100 m off; at its side a minute later it was there): said so, not «air».
                if (ba.GetChunkAtBlockPos(p) == null)
                {
                    sb.Append(P(p)).Append(": not loaded now")
                      .Append(me != null ? " (" + (int)me.DistanceTo(new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5)) + " m from me)" : "")
                      .Append(": what is there is not known from here — go there and look\n");
                    continue;
                }
                Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
                Block f = ba.GetBlock(p, BlockLayersAccess.Fluid);
                sb.Append(P(p)).Append(": ").Append(b == null || b.Code == null ? "?" : b.Code.ToShortString());
                if (f != null && f.Id != 0) sb.Append(" + ").Append(f.Code.ToShortString());
                BlockEntity be = ba.GetBlockEntity(p);
                if (be != null)
                {
                    sb.Append(" [").Append(be.GetType().Name).Append(']');
                    IInventory inv = InventoryAt(be);
                    bool shut = ShutAway(be);               // inside is seen by opening it, as a player does (StoreLooks.cs)
                    if (shut) sb.Append(" closed: what is inside is not seen from here — open it to know (lookin; склады осмотреть)");
                    else if (inv != null) sb.Append(" contains: ").Append(InvText(inv));
                    if (dy == 0 && !shut)
                    {
                        // Signs render their words into a mesh rather than GetBlockInfo.
                        // Read the saved words explicitly; JSON keeps line breaks and
                        // quotes distinguishable from the surrounding inspection report.
                        if (be is BlockEntitySign sign)
                            sb.Append(" | text=").Append(Newtonsoft.Json.JsonConvert.SerializeObject(sign.text ?? ""));
                        else if (be is BlockEntitySignPost signpost)
                        {
                            var directions = new JObject();
                            string[] keys = { "n", "ne", "e", "se", "s", "sw", "w", "nw" };
                            for (int i = 0; i < keys.Length; i++)
                                directions[keys[i]] = signpost.textByCardinalDirection != null && i < signpost.textByCardinalDirection.Length
                                    ? signpost.textByCardinalDirection[i] ?? "" : "";
                            sb.Append(" | directions=").Append(directions.ToString(Newtonsoft.Json.Formatting.None));
                        }
                        // What a player reads looking at it: fill, temperature, burn time...
                        var info = new StringBuilder();
                        try { be.GetBlockInfo(null, info); }
                        catch (Exception) { }
                        string text = NoTags(info.ToString()).Trim();
                        if (text.Length > 0) sb.Append(" | ").Append(text.Replace("\r", "").Replace("\n", "; "));
                    }
                }
                sb.Append('\n');
            }
            return sb.ToString().TrimEnd('\n');
        }

        /// <summary>The game's info text without its markup (&lt;font&gt;, &lt;br&gt;...).</summary>
        static string NoTags(string s)
        {
            var sb = new StringBuilder();
            bool inTag = false;
            foreach (char c in s)
            {
                if (c == '<') inTag = true;
                else if (c == '>') inTag = false;
                else if (!inTag) sb.Append(c);
            }
            return sb.ToString();
        }

        static string InvText(IInventory inv)
        {
            var sb = new StringBuilder();
            for (int i = 0; i < inv.Count; i++)
            {
                if (inv[i] == null || inv[i].Empty) continue;
                if (sb.Length > 0) sb.Append(", ");
                sb.Append('[').Append(i).Append("] ").Append(CodeOf(inv[i])).Append(" x").Append(inv[i].StackSize);
            }
            return sb.Length == 0 ? "nothing" : sb.ToString();
        }

        const int FindNear = 24, FindLoadMax = 64, FindFarMax = 512;

        /// <summary>
        /// Nearest blocks whose code contains `what` (or trees: what=tree [wood=oak]), around the bot or a point.
        /// r=1..64: that square, every block (unloaded parts are loaded and the order has to be repeated). r=65..512: the
        /// far look — chunks nearest first, only those holding such a block are read, unloaded ones are asked to load (the
        /// nearest few) and named in the answer. No r: 24 first, nothing there — further by itself up to 512 (17.10 e150:
        /// Клод found no oak within 64 and asked the player, the forest stood 65 m off: «если не могут что то найти рядом
        /// ищут дальше»).
        /// </summary>
        string FindOrder(JObject o)
        {
            string what = (string)o["what"] ?? (string)o["text"];
            if (string.IsNullOrEmpty(what)) throw new TaskFail("what=... (part of a block code, or tree)");
            Vec3d c = o["x"] != null || o["player"] != null || o["pos"] != null ? TargetOf(o) : (bot != null ? bot.ServerPos.XYZ : lastPos);
            bool auto = o["r"] == null;
            int r = auto ? FindNear : Math.Max(1, Math.Min(FindFarMax, (int)o["r"]));
            int bx = (int)Math.Floor(c.X), bz = (int)Math.Floor(c.Z);
            int load = Math.Min(FindLoadMax, r);
            if (LoadArea(bx - load, bz - load, bx + load, bz + load) > 0)
            {
                // once=true: asked only for the land to load ahead (a walk's or a scouting's hops, macros.py) — that is under
                // way, no failure (20.10 e399: 10–14 «part of that area is not loaded» in a burst before each scout of
                // Твердислав and Богумила, taken by the overseer for a loop and by their agents for their own finds failing).
                if ((bool?)o["once"] ?? false) return "the land round " + bx + " " + bz + " is loading now (asked ahead)";
                throw new TaskFail("part of that area is not loaded; loading it now, ask again in a few seconds");
            }
            bool tree = what == "tree";
            string wood = tree ? (string)o["wood"] : null;
            string low = what.ToLowerInvariant();
            System.Func<Block, bool> match = tree
                ? (System.Func<Block, bool>)(b => IsTreeWood(b) && (wood == null || b.Code.Path.Contains(wood)))
                : (b => b.Code != null && b.Code.ToShortString().ToLowerInvariant().Contains(low));
            var sb = new StringBuilder();
            string far = "";
            // Water is a fluid layer over the cell, not its block (18.10 e297: «nothing like water within 512 m» by the
            // pond of Смоляной Бор, inspect there «air + water-still-7»): looked for there too when it may match.
            bool fluid = false;
            if (!tree)
                foreach (Block fb in sapi.World.Blocks)
                    if (fb != null && fb.Code != null && fb.IsLiquid() && match(fb)) { fluid = true; break; }
            // n= how many (1..64, 12 by default); trees one line each — a thick trunk (2x2) has several feet (17.10
            // the player: «бот получит координаты, и что это за дерево… если запросить 10 деревьев — список»).
            bool wantN = o["n"] != null;
            int n = Math.Max(1, Math.Min(64, wantN ? (int)o["n"] : 12));
            int take = tree ? Math.Min(256, n * 4) : n;
            List<BlockPos> hits = r <= FindLoadMax ? FindNearBlocks(c, r, match, tree, take, fluid) : FindFar(c, r, match, tree, take, out far, fluid);
            if (tree) hits = OneFootPerTree(hits, n);
            if (auto && (hits.Count == 0 || wantN && hits.Count < n))
            {
                int near = hits.Count;
                hits = FindFar(c, FindFarMax, match, tree, take, out far, fluid);
                if (tree) hits = OneFootPerTree(hits, n);
                sb.Append(near == 0 ? "nothing" : "only " + near).Append(" within ").Append(FindNear).Append(" m; looked further, up to ")
                  .Append(FindFarMax).Append(" m:\n");
                r = FindFarMax;
            }
            foreach (BlockPos p in hits) FoundLine(sb, p, c, tree, fluid);
            // The metres are from the place asked about; the walk is from where the bot stands (19.10 e301: «log-grown-pine
            // (4.53 m)» read as near, 110 m off).
            bool elsewhere = bot != null && HorizDist(bot.ServerPos.XYZ, c) > 8;
            if (hits.Count > 0 && elsewhere) sb.Append("(metres from ").Append(P(new BlockPos((int)Math.Floor(c.X), (int)Math.Floor(c.Y), (int)Math.Floor(c.Z), 0)))
                .Append(", the place asked about; I am ").Append(N(HorizDist(bot.ServerPos.XYZ, c))).Append(" m from it)\n");
            if (hits.Count == 0) sb.Append("nothing like ").Append(tree && wood != null ? "tree wood=" + wood : what).Append(" within ").Append(r).Append(" m\n");
            if (far.Length > 0) sb.Append(far).Append('\n');
            return sb.ToString().TrimEnd('\n');
        }

        /// <summary>Within 64: every block of the square (the old find), trees as the feet of their trunks.</summary>
        List<BlockPos> FindNearBlocks(Vec3d c, int r, System.Func<Block, bool> match, bool tree, int max = 12, bool fluid = false)
        {
            if (!tree) return FindBlocks(c, r, 16, match, max, fluid);
            var seen = new List<BlockPos>();
            foreach (BlockPos p in FindBlocks(c, r, 16, match, 3000))
            {
                if (!IsTrunkFoot(p)) continue;
                seen.Add(p);
                if (seen.Count >= max) break;
            }
            return seen;
        }

        /// <summary>
        /// The feet of trunks, nearest first, one per tree: a foot next to a kept one (a step aside, a couple up or down)
        /// of the same wood is the same thick trunk (2x2 redwood, kapok, an old oak).
        /// </summary>
        List<BlockPos> OneFootPerTree(List<BlockPos> feet, int max)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var kept = new List<BlockPos>();
            var wood = new List<string>();
            foreach (BlockPos p in feet)
            {
                string w = ba.GetBlock(p).Variant["wood"] ?? ba.GetBlock(p).Code.Path;
                bool same = false;
                for (int i = 0; i < kept.Count && !same; i++)
                    same = wood[i] == w && Math.Abs(kept[i].X - p.X) <= 1 && Math.Abs(kept[i].Z - p.Z) <= 1 && Math.Abs(kept[i].Y - p.Y) <= 2;
                if (same) continue;
                kept.Add(p);
                wood.Add(w);
                if (kept.Count >= max) break;
            }
            return kept;
        }

        bool IsTrunkFoot(BlockPos p)
        {
            Block below = sapi.World.BlockAccessor.GetBlock(p.DownCopy());
            return !(IsTreeWood(below) || below.Id == 0 || below.BlockMaterial == EnumBlockMaterial.Leaves);
        }

        /// <summary>
        /// The far look, up to 512: chunk columns nearest first, 48 blocks up and down; a chunk is read only when its
        /// palette holds a matching block, and the look stops once nothing nearer can come. Unloaded columns are not
        /// waited for: the nearest 32 are asked to load and `note` says how many were not seen.
        /// </summary>
        List<BlockPos> FindFar(Vec3d c, int r, System.Func<Block, bool> match, bool tree, int max, out string note, bool fluid = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize;
            var isMatch = new bool[sapi.World.Blocks.Count];
            var ids = new List<int>();
            for (int i = 0; i < sapi.World.Blocks.Count; i++)
            {
                Block b = sapi.World.Blocks[i];
                if (b == null || b.Id == 0 || b.Code == null || b.BlockId >= isMatch.Length || !match(b)) continue;
                if (!isMatch[b.BlockId]) ids.Add(b.BlockId);
                isMatch[b.BlockId] = true;
            }
            var found = new List<BlockPos>();
            var dist = new List<double>();
            note = "";
            if (ids.Count == 0) return found;
            int bx = (int)Math.Floor(c.X), by = (int)Math.Floor(c.Y), bz = (int)Math.Floor(c.Z);
            int cy1 = Math.Max(0, (by - 48) / cs), cy2 = Math.Min(sapi.WorldManager.MapSizeY / cs - 1, (by + 48) / cs);
            var cols = new List<int[]>();
            var colDist = new List<double>();
            for (int cx = FloorDiv(bx - r, cs); cx <= FloorDiv(bx + r, cs); cx++)
                for (int cz = FloorDiv(bz - r, cs); cz <= FloorDiv(bz + r, cs); cz++)
                {
                    double dx = Math.Max(0, Math.Max(cx * cs - c.X, c.X - (cx + 1) * cs));
                    double dz = Math.Max(0, Math.Max(cz * cs - c.Z, c.Z - (cz + 1) * cs));
                    cols.Add(new[] { cx, cz });
                    colDist.Add(dx * dx + dz * dz);
                }
            var order = new int[cols.Count];
            for (int i = 0; i < order.Length; i++) order[i] = i;
            System.Array.Sort(colDist.ToArray(), order);
            var missing = new List<int[]>();
            int read = 0;
            var pos = new BlockPos(0, 0, 0, 0);
            foreach (int k in order)
            {
                if (found.Count >= max && colDist[k] > dist[found.Count - 1]) break;
                int cx = cols[k][0], cz = cols[k][1];
                if (sapi.WorldManager.GetMapChunk(cx, cz) == null) { missing.Add(cols[k]); continue; }
                // A liquid sought (water): on the top of each column, where a pond or a river lies (the fluid layer is not
                // in a chunk's palette of blocks).
                if (fluid)
                {
                    for (int x = cx * cs; x < cx * cs + cs; x++)
                        for (int z = cz * cs; z < cz * cs + cs; z++)
                        {
                            if (Math.Abs(x - bx) > r || Math.Abs(z - bz) > r) continue;
                            pos.Set(x, ba.GetRainMapHeightAt(x, z), z);
                            if (Math.Abs(pos.Y - by) > 48) continue;
                            Block fl = ba.GetBlock(pos, BlockLayersAccess.Fluid);
                            if (fl == null || fl.Id == 0 || !match(fl)) continue;
                            double d = (x + 0.5 - c.X) * (x + 0.5 - c.X) + (z + 0.5 - c.Z) * (z + 0.5 - c.Z) + (pos.Y - c.Y) * (pos.Y - c.Y) * 0.25;
                            int at = dist.Count;
                            while (at > 0 && dist[at - 1] > d) at--;
                            if (at >= max) continue;
                            dist.Insert(at, d);
                            found.Insert(at, pos.Copy());
                            if (found.Count > max) { found.RemoveAt(max); dist.RemoveAt(max); }
                        }
                }
                for (int cy = cy1; cy <= cy2; cy++)
                {
                    IWorldChunk ch = ba.GetChunk(cx, cy, cz);
                    if (ch == null) continue;
                    ch.Unpack_ReadOnly();
                    var data = ch.Data;
                    if (data == null) continue;
                    bool any = false;
                    foreach (int id in ids) if (data.ContainsBlock(id)) { any = true; break; }
                    if (!any) continue;
                    read++;
                    int n = cs * cs * cs;
                    for (int i = 0; i < n; i++)
                    {
                        int id = data[i];
                        if (id <= 0 || id >= isMatch.Length || !isMatch[id]) continue;
                        int x = cx * cs + i % cs, y = cy * cs + i / (cs * cs), z = cz * cs + (i / cs) % cs;
                        if (Math.Abs(x - bx) > r || Math.Abs(z - bz) > r || Math.Abs(y - by) > 48) continue;
                        double d = (x + 0.5 - c.X) * (x + 0.5 - c.X) + (z + 0.5 - c.Z) * (z + 0.5 - c.Z) + (y - c.Y) * (y - c.Y) * 0.25;
                        int at = dist.Count;
                        while (at > 0 && dist[at - 1] > d) at--;
                        if (at >= max) continue;
                        pos.Set(x, y, z);
                        if (tree && !IsTrunkFoot(pos) || fluid && found.Contains(pos)) continue;
                        dist.Insert(at, d);
                        found.Insert(at, pos.Copy());
                        if (found.Count > max) { found.RemoveAt(max); dist.RemoveAt(max); }
                    }
                }
            }
            if (missing.Count > 0)
            {
                int ask = Math.Min(32, missing.Count);
                for (int i = 0; i < ask; i++) Keep(missing[i][0], missing[i][1]);
                note = "(" + missing.Count + " of " + cols.Count + " map columns there were not loaded and not seen; the nearest "
                    + ask + " are loading now: ask again in half a minute, or go that way)";
            }
            return found;
        }

        /// <summary>A found block; a tree with its logs: a young one (one log under the crown) is not worth felling for timber.</summary>
        void FoundLine(StringBuilder sb, BlockPos p, Vec3d c, bool tree = false, bool fluid = false)
        {
            Block found = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Solid);
            if (fluid && (found == null || found.Id == 0 || found.Replaceable >= 6000))
            {
                Block fl = sapi.World.BlockAccessor.GetBlock(p, BlockLayersAccess.Fluid);
                if (fl != null && fl.Id != 0) found = fl;
            }
            sb.Append(P(p)).Append(' ').Append(found.Code.ToShortString())
              .Append(" (").Append(N(Math.Sqrt(Sq(p.X + 0.5 - c.X) + Sq(p.Z + 0.5 - c.Z)))).Append(" m");
            if (tree)
            {
                int logs = TreeLogs(p);
                sb.Append(", ").Append(logs).Append(logs == 1 ? " log" : " logs").Append(logs < GrownTreeLogs ? ", young" : "");
            }
            sb.Append(")\n");
        }

        /// <summary>Blocks whose code contains a text, nearest first.</summary>
        List<BlockPos> FindBlocks(Vec3d around, int r, int vr, System.Func<Block, bool> match, int max, bool fluid = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var found = new List<BlockPos>();
            var dist = new List<double>();
            int cx = (int)Math.Floor(around.X), cy = (int)Math.Floor(around.Y), cz = (int)Math.Floor(around.Z);
            var pos = new BlockPos(0, 0, 0, 0);
            for (int x = cx - r; x <= cx + r; x++)
            {
                for (int z = cz - r; z <= cz + r; z++)
                {
                    for (int y = cy - vr; y <= cy + vr; y++)
                    {
                        pos.Set(x, y, z);
                        Block b = ba.GetBlock(pos, BlockLayersAccess.Solid);
                        if ((b == null || b.Id == 0 || !match(b)) && fluid) b = ba.GetBlock(pos, BlockLayersAccess.Fluid);
                        if (b == null || b.Id == 0 || !match(b)) continue;
                        double d = (x - around.X) * (x - around.X) + (y - around.Y) * (y - around.Y) + (z - around.Z) * (z - around.Z);
                        int i = dist.Count;
                        while (i > 0 && dist[i - 1] > d) i--;
                        if (i >= max) continue;
                        dist.Insert(i, d);
                        found.Insert(i, pos.Copy());
                        if (found.Count > max) { found.RemoveAt(max); dist.RemoveAt(max); }
                    }
                }
            }
            return found;
        }
    }
}
