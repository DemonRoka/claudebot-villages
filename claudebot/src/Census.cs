using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The stores' census (the player, 10.10: «мод опрашивает сундуки и хранит список — в каком сундуке что лежит; боты и
    /// агенты обращаются к нему»): once a minute, without anyone asking, every store round each village's centre (and
    /// round the stores the board lists at the player's base) — chests, vessels, crates, baskets, trunks, piles on the
    /// floor, tools at a wall — with what lies in it, and what each player online carries. Written to
    /// claudebots/stores.json; an area whose chunks are not loaded keeps its last look (with its time).
    /// </summary>
    public partial class StoreCensus : ModSystem
    {
        const double Every = 60;            // seconds between two censuses
        const int VillageR = 48;            // blocks round a village's centre
        const int StoreR = 6;               // round a store the board lists (the base's chests and barns)
        const int Vr = 12;                  // up and down from the ground at the centre (cellars, lofts)
        // The whole base round the board's baseSpot (12.10: «нпс должны чётко и всегда знать, где и в каких
        // сундуках на базе что есть» — the census saw only 6 blocks round the six stores on the board, and the corridor's
        // chests, the mill, Аве's house were not in it): the board's baseArea {r, down, up} or these.
        const int BaseR = 64, BaseDown = 32, BaseUp = 16;

        ICoreServerAPI sapi;
        string path, boardPath, nowPath;
        double last;
        System.Reflection.PropertyInfo chunkEntitiesProp;
        System.Reflection.FieldInfo rackInvField;
        readonly Dictionary<string, JObject> areas = new Dictionary<string, JObject>();
        int missing;                        // chunks of the current look that are not loaded
        readonly HashSet<string> missingChunks = new HashSet<string>();     // their keys "cx,cy,cz"
        double again;                       // a second look after the columns asked for have loaded
        JArray lastPlayers = new JArray();  // what the players carried at the last look (kept in a touch's write)
        readonly HashSet<string> touched = new HashSet<string>();      // stores a bot took from or put into since the last write

        /// <summary>
        /// A store a bot has just taken from or put into (Items.cs TakeFrom/PutInto): its row in the census is looked at
        /// again on the next tick, not a minute on (25.10 e491 Михаил: «restock pickaxe-iron» took the last pickaxe of the
        /// chest at 15:56:01, and the census still had it there — the next restock at 15:56:03 went to it, «no matching
        /// items»). Only a store the census already lists; a new one waits for the look.
        /// </summary>
        public void Touched(BlockPos pos)
        {
            if (pos == null) return;
            string key = pos.X + "," + pos.Y + "," + pos.Z;
            touched.Add(key);
            // (in the resident's own tick: what it changed without the game's SlotModified is its deed — StoreJournal.cs)
            if (watches.TryGetValue(key, out Watch w))
            {
                try
                {
                    Resync(w, null, null);
                }
                catch (Exception) { }
            }
        }

        /// <summary>The touched stores' rows as they are now, and the census written; nothing when none of them is listed.</summary>
        void LookTouched()
        {
            if (touched.Count == 0) return;
            bool changed = false;
            foreach (JObject a in areas.Values)
            {
                if (!(a["stores"] is JArray stores)) continue;
                for (int i = stores.Count - 1; i >= 0; i--)
                {
                    if (!(stores[i] is JObject s) || !(s["pos"] is JArray p) || p.Count < 3) continue;
                    string key = (int)p[0] + "," + (int)p[1] + "," + (int)p[2];
                    if (!touched.Contains(key)) continue;
                    BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(new BlockPos((int)p[0], (int)p[1], (int)p[2], 0));
                    JObject now = be == null ? null : Store(be);
                    if (now == null) stores.RemoveAt(i);            // a pile taken up whole, a chest broken
                    else
                    {
                        if (s["claim"] != null) now["claim"] = s["claim"];
                        if (s["pit"] != null) now["pit"] = s["pit"];
                        now["seen"] = Math.Round(Now(), 1);
                        stores[i] = now;
                    }
                    changed = true;
                }
            }
            touched.Clear();
            if (changed) Write();
        }

        /// <summary>Asks the game to load every chunk column of every place (not kept: they unload as usual).</summary>
        void LoadPlaces()
        {
            int cs = GlobalConstants.ChunkSize, asked = 0;
            foreach (JObject place in Places())
            {
                var circles = place["circles"] as JArray ?? new JArray(place);
                foreach (JToken t in circles)
                {
                    int x = (int)t["x"], z = (int)t["z"], r = (int)t["r"];
                    for (int cx = FloorDiv(x - r, cs); cx <= FloorDiv(x + r, cs); cx++)
                        for (int cz = FloorDiv(z - r, cs); cz <= FloorDiv(z + r, cs); cz++)
                        {
                            if (sapi.WorldManager.GetMapChunk(cx, cz) != null || asked >= 96) continue;
                            sapi.WorldManager.LoadChunkColumnPriority(cx, cz);
                            asked++;
                        }
                }
            }
            if (asked > 0) sapi.Logger.Notification("[ClaudeBot] stores census: loading " + asked + " chunk columns to look at");
        }

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            path = Path.Combine(GamePaths.DataPath, "claudebots", "stores.json");
            boardPath = Path.Combine(GamePaths.DataPath, "claudebots", "village.json");
            nowPath = Path.Combine(GamePaths.DataPath, "claudebots", "census-now");
            // The last census: areas not loaded now keep what they held then.
            try
            {
                if (File.Exists(path) && JObject.Parse(File.ReadAllText(path))["areas"] is JArray arr)
                    foreach (JToken t in arr)
                        if (t is JObject a && (string)a["key"] != null) areas[(string)a["key"]] = a;
            }
            catch (Exception) { }
            api.Event.RegisterGameTickListener(TickWatch.Watched("census", Tick), 5000);
            JournalStart(api);                  // every store listed is watched: StoreJournal.cs
            HouseholdStart(api);                // ripe beds, pens, rot, the storm: Household.cs
        }

        static double Now() => DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;

        void Tick(float dt)
        {
            Safe("household", HouseholdTick);   // the storm, and news told to the residents near (Household.cs)
            // A look asked for now (a resident's «склады обновить»: the file claudebots/census-now), else once a minute.
            bool asked = false;
            try
            {
                if (File.Exists(nowPath))
                {
                    File.Delete(nowPath);
                    asked = Now() - last > 3;
                }
            }
            catch (Exception) { }
            if (asked)
            {
                // The whole of each place loaded for the look (a resident's request: nothing of its stores unseen), then
                // looked at again once the columns came in.
                try
                {
                    LoadPlaces();
                }
                catch (Exception e)
                {
                    sapi.Logger.Warning("[ClaudeBot] stores census, loading: " + e.Message);
                }
                again = Now() + 4;
            }
            else if (again > 0 && Now() >= again)
            {
                again = 0;
                asked = true;
            }
            if (!asked && Now() - last < Every)
            {
                try
                {
                    LookTouched();
                }
                catch (Exception e)
                {
                    touched.Clear();
                    sapi.Logger.Warning("[ClaudeBot] stores census, a store looked at again: " + e.Message);
                }
                return;
            }
            touched.Clear();                    // the whole look sees them anyway
            last = Now();
            try
            {
                Census();
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] stores census: " + e.Message);
            }
        }

        /// <summary>Where to look: a circle round each village's centre, a small one round each store of the base.</summary>
        List<JObject> Places()
        {
            var list = new List<JObject>();
            if (!File.Exists(boardPath)) return list;
            JObject b = JObject.Parse(File.ReadAllText(boardPath));
            if (b["villages"] is JArray vs)
                foreach (JToken t in vs)
                {
                    if (!(t is JObject v) || !(v["center"] is JArray c) || c.Count < 2) continue;
                    var place = new JObject
                    {
                        ["key"] = "village-" + (string)v["id"], ["name"] = (string)v["name"] ?? "деревня",
                        ["x"] = (int)c[0], ["z"] = (int)c[c.Count - 1], ["r"] = VillageR
                    };
                    place["circles"] = VillageCensusPlaces(v, place);
                    list.Add(place);
                }
            var circles = new JArray();
            if (b["baseSpot"] is JArray bs && bs.Count >= 3)
            {
                JObject ba = b["baseArea"] as JObject;
                circles.Add(new JObject
                {
                    ["x"] = (int)bs[0], ["y"] = (int)bs[1], ["z"] = (int)bs[2],
                    ["r"] = (int?)ba?["r"] ?? BaseR, ["down"] = (int?)ba?["down"] ?? BaseDown, ["up"] = (int?)ba?["up"] ?? BaseUp
                });
            }
            if (b["stores"] is JArray ss)
                foreach (JToken t in ss)
                {
                    if (!(t is JObject s) || !(s["pos"] is JArray p) || p.Count < 3) continue;
                    circles.Add(new JObject { ["x"] = (int)p[0], ["y"] = (int)p[1], ["z"] = (int)p[2], ["r"] = StoreR });
                }
            if (circles.Count > 0) list.Add(new JObject { ["key"] = "base", ["name"] = "база игрока", ["circles"] = circles });
            return list;
        }

        void Census()
        {
            double t0 = Now();
            var seen = new HashSet<string>();
            int stores = 0;
            WatchBegin();
            foreach (JObject place in Places())
            {
                string key = (string)place["key"];
                seen.Add(key);
                JObject look = Look(place);
                if (look == null) continue;           // not loaded: the last look stays
                stores += ((JArray)look["stores"]).Count;
                areas[key] = look;
            }
            foreach (string k in new List<string>(areas.Keys)) if (!seen.Contains(k)) areas.Remove(k);
            WatchEnd();
            Safe("household, beds", BedsDone);  // the beds turned ripe or withered in this look, one news a field (Household.cs)
            Safe("household, pens", PensLook);
            lastPlayers = Players();
            Write();
            Safe("lived looks", LivedOnce);
            double ms = (Now() - t0) * 1000;
            if (ms > 200) sapi.Logger.Notification("[ClaudeBot] stores census took " + Math.Round(ms) + " ms (" + stores + " stores)");
        }

        /// <summary>stores.json: every area as last looked at, the players, and the land claims.</summary>
        void Write()
        {
            var arr = new JArray();
            foreach (JObject a in areas.Values) arr.Add(a);
            var o = new JObject { ["ts"] = Math.Round(Now(), 1), ["every"] = Every, ["areas"] = arr, ["players"] = lastPlayers,
                                  ["claims"] = Claims(), ["recent"] = RecentArray(), ["journal"] = JournalStats(),
                                  ["household"] = HouseholdText() };
            // A reader on Windows (the service, the panel) holds the file for a moment without delete sharing, and the
            // replace fails (20.11 «Проба»: 67 lost writes in 40 min, the residents saw a stale census): a few quick tries.
            string tmp = path + ".tmp";
            Exception last = null;
            try
            {
                File.WriteAllText(tmp, o.ToString(Formatting.None));
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write stores.json: " + e.Message);
                return;
            }
            for (int i = 0; i < 5; i++)
            {
                try
                {
                    File.Move(tmp, path, true);
                    return;
                }
                catch (Exception e)
                {
                    last = e;
                    System.Threading.Thread.Sleep(15 * (i + 1));
                }
            }
            sapi.Logger.Warning("[ClaudeBot] cannot write stores.json: " + (last != null ? last.Message : "?"));
        }

        bool claimsWarned;

        /// <summary>
        /// The land claims not open to everyone (a trader's camp, a player's land): {owner, player, areas: [[x1,y1,z1,x2,y2,
        /// z2], …]} — so a resident chooses a place to build outside them, as a player sees a claim before he builds
        /// («Брод» №36, 01.11: Будимир's hut drawn 3 cells into the trader's claim — «not mine to fill»).
        /// </summary>
        JArray Claims()
        {
            var arr = new JArray();
            try
            {
                // (by reflection: the game's compiler does not see List<> in the API's signatures — Claims.All, Areas)
                object claimsApi = sapi.World.Claims;
                var all = claimsApi.GetType().GetProperty("All")?.GetValue(claimsApi) as System.Collections.IEnumerable;
                if (all == null) return arr;
                foreach (object o in all)
                {
                    var c = o as LandClaim;
                    if (c == null || c.AllowUseEveryone) continue;
                    object areasObj = (object)c.GetType().GetField("Areas")?.GetValue(c) ?? c.GetType().GetProperty("Areas")?.GetValue(c);
                    var areaList = areasObj as System.Collections.IEnumerable;
                    if (areaList == null) continue;
                    var cubes = new JArray();
                    foreach (object ao in areaList)
                    {
                        var a = ao as Cuboidi;
                        if (a != null) cubes.Add(new JArray(a.X1, a.Y1, a.Z1, a.X2, a.Y2, a.Z2));
                    }
                    arr.Add(new JObject
                    {
                        ["owner"] = string.IsNullOrEmpty(c.LastKnownOwnerName) ? "someone" : c.LastKnownOwnerName,
                        ["player"] = !string.IsNullOrEmpty(c.OwnedByPlayerUid),
                        ["areas"] = cubes
                    });
                    if (arr.Count >= 256) break;
                }
            }
            catch (Exception e)
            {
                if (!claimsWarned) sapi.Logger.Warning("[ClaudeBot] land claims not read for the census: " + e.Message);
                claimsWarned = true;
            }
            return arr;
        }

        /// <summary>The stores of one place (a circle, or several: the base's stores), or null when none of it is loaded.</summary>
        JObject Look(JObject place)
        {
            var circles = place["circles"] as JArray ?? new JArray(place);
            var list = new List<JObject>();
            var objects = new List<JObject>();
            var seenObjects = new HashSet<string>();
            objectChunks.Clear();
            var seenPos = new HashSet<string>();
            bool any = false;
            int[] mid = null;
            missing = 0;
            missingChunks.Clear();
            foreach (JToken c in circles)
            {
                int[] at = LookCircle((JObject)c, list, seenPos, objects, seenObjects);
                if (at == null) continue;
                any = true;
                if (mid == null) mid = at;
            }
            if (!any) return null;
            // The stores of the chunks not loaded now stay as the last look saw them (with that look's time): a part of
            // the base unloading must not make its chests vanish from what the residents know (12.10).
            int cs = GlobalConstants.ChunkSize;
            if (missingChunks.Count > 0 && areas.TryGetValue((string)place["key"], out JObject prev) && prev["stores"] is JArray old)
                foreach (JToken t in old)
                {
                    if (!(t is JObject s) || !(s["pos"] is JArray p) || p.Count < 3) continue;
                    int px = (int)p[0], py = (int)p[1], pz = (int)p[2];
                    if (seenPos.Contains(px + "," + py + "," + pz)) continue;
                    if (!missingChunks.Contains(FloorDiv(px, cs) + "," + FloorDiv(py, cs) + "," + FloorDiv(pz, cs))) continue;
                    var kept = (JObject)s.DeepClone();
                    if (kept["seen"] == null) kept["seen"] = prev["t"];
                    list.Add(kept);
                    seenPos.Add(px + "," + py + "," + pz);
                }
            list.Sort((a, b) => string.CompareOrdinal(a["pos"].ToString(Formatting.None), b["pos"].ToString(Formatting.None)));
            KeepObjects(place, objects, seenObjects);
            // Another's claim (a trader's camp, someone's land) is not the place's: its chests, crates, fires go to «claimed»,
            // not to the stores and objects the residents use (25.10 «Железный Брод»: the trader's camp 28 m from the centre
            // was the village's stores — storeall went there five times, the roast to the trader's firepit).
            bool village = ((string)place["key"] ?? "").StartsWith("village-");
            var claimed = new JArray();
            var claimedObjects = new JArray();
            list.RemoveAll(s => Aside(s, village, claimed));
            objects.RemoveAll(s => Aside(s, village, claimedObjects));
            var arr = new JArray();
            foreach (JObject s in list) arr.Add(s);
            return new JObject
            {
                ["key"] = place["key"], ["name"] = place["name"], ["center"] = new JArray(mid[0], mid[1], mid[2]),
                ["r"] = place["r"] ?? StoreR, ["t"] = Math.Round(Now(), 1), ["stores"] = arr,
                ["claimed"] = claimed, ["claimedObjects"] = claimedObjects,
                ["objects"] = new JArray(objects), ["objectsVersion"] = 1,
                ["coverage"] = place["circles"]?.DeepClone(),
                ["missing"] = missing           // chunks of it not loaded: what lies there is not in this look
            };
        }

        /// <summary>The stores in one circle into the list (each place once); its middle, or null when not loaded.</summary>
        int[] LookCircle(JObject place, List<JObject> list, HashSet<string> seenPos, List<JObject> objects, HashSet<string> seenObjects)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int x = (int)place["x"], z = (int)place["z"], r = (int)place["r"];
            int cs = GlobalConstants.ChunkSize;
            int y = place["y"] != null ? (int)place["y"] : ba.GetTerrainMapheightAt(new BlockPos(x, 0, z, 0));
            if (y <= 0) return null;
            bool loaded = false;
            int x1 = x - r, x2 = x + r, z1 = z - r, z2 = z + r;
            int y1 = y - ((int?)place["down"] ?? Vr), y2 = y + ((int?)place["up"] ?? Vr);
            if (chunkEntitiesProp == null) chunkEntitiesProp = typeof(IWorldChunk).GetProperty("BlockEntities");
            for (int cx = FloorDiv(x1, cs); cx <= FloorDiv(x2, cs); cx++)
                for (int cz = FloorDiv(z1, cs); cz <= FloorDiv(z2, cs); cz++)
                    for (int cy = FloorDiv(y1, cs); cy <= FloorDiv(y2, cs); cy++)
                    {
                        IWorldChunk ch = ba.GetChunk(cx, cy, cz);
                        if (ch == null)
                        {
                            if (missingChunks.Add(cx + "," + cy + "," + cz)) missing++;
                            continue;
                        }
                        loaded = true;
                        foreach (BlockPos p in ObjectCells(ch, cx, cy, cz))
                        {
                            if (p.X < x1 || p.X > x2 || p.Z < z1 || p.Z > z2 || p.Y < y1 || p.Y > y2) continue;
                            if (!seenObjects.Add(p.X + "," + p.Y + "," + p.Z)) continue;
                            JObject obj = ObjectInfo(p);
                            if (obj != null) objects.Add(obj);
                        }
                        // The API's Dictionary is out of the mod compiler's reach: read as a plain IDictionary.
                        var all = chunkEntitiesProp == null ? null : chunkEntitiesProp.GetValue(ch) as System.Collections.IDictionary;
                        if (all == null) continue;
                        foreach (object o in all.Values)
                        {
                            var be = o as BlockEntity;
                            if (be == null || be.Pos.X < x1 || be.Pos.X > x2 || be.Pos.Z < z1 || be.Pos.Z > z2 || be.Pos.Y < y1 || be.Pos.Y > y2) continue;
                            if (!seenPos.Add(be.Pos.X + "," + be.Pos.Y + "," + be.Pos.Z)) continue;
                            if (be is BlockEntityFarmland bed)
                            {
                                BedSeen(bed);           // what grows on it against the last look (Household.cs)
                                continue;
                            }
                            JObject s = Store(be);
                            // A ruin's chest in the ground is no store the residents know (e175: the census held Марфа's
                            // «склад у погреба», a chest-east under the gravel, and `store`/putaway went for it).
                            if (Buried(ba, be.Pos)) continue;
                            if (s != null) list.Add(s);
                            WatchStore(be);         // its changes from now on, live (StoreJournal.cs; shelves too)
                        }
                    }
            return loaded ? new[] { x, y, z } : null;
        }

        static int FloorDiv(int a, int b) => a >= 0 ? a / b : (a - b + 1) / b;

        /// <summary>Every side of the block under a full cube: closed in the ground, none sees or opens it.</summary>
        static bool Buried(IBlockAccessor ba, BlockPos pos)
        {
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                Block b = ba.GetBlock(pos.AddCopy(f), BlockLayersAccess.Solid);
                if (b == null || b.Id == 0 || b.CollisionBoxes == null || b.CollisionBoxes.Length != 1) return false;
                Cuboidf c = b.CollisionBoxes[0];
                if (!(c.X1 <= 0 && c.Y1 <= 0 && c.Z1 <= 0 && c.X2 >= 1 && c.Y2 >= 1 && c.Z2 >= 1)) return false;
            }
            return true;
        }

        /// <summary>Whose claim the cell is in, when that is not the place's own: in a village any claim that does not let
        /// everyone use things (a trader's camp, a player's land); at the base only a claim of no player (a trader's) — the
        /// base's own land is its player's. Null: the place's own.</summary>
        string ForeignClaim(BlockPos pos, bool village)
        {
            LandClaim[] claims = sapi.World.Claims.Get(pos);
            if (claims == null) return null;
            foreach (LandClaim c in claims)
            {
                if (c == null || c.AllowUseEveryone) continue;
                if (!village && !string.IsNullOrEmpty(c.OwnedByPlayerUid) && sapi.PlayerData.GetPlayerDataByUid(c.OwnedByPlayerUid) != null) continue;
                return string.IsNullOrEmpty(c.LastKnownOwnerName) ? "someone" : c.LastKnownOwnerName;
            }
            return null;
        }

        /// <summary>A store or object in another's claim: marked with the owner and moved to `into` (true: taken out).</summary>
        bool Aside(JObject s, bool village, JArray into)
        {
            if (!(s["pos"] is JArray p) || p.Count < 3) return false;
            string owner = ForeignClaim(new BlockPos((int)p[0], (int)p[1], (int)p[2], 0), village);
            if (owner == null) return false;
            s["claim"] = owner;
            into.Add(s);
            return true;
        }

        internal JObject RowOf(BlockEntity be) => Store(be);

        bool livedDone;

        /// <summary>
        /// Once on a server, when knowledge of closed stores became each resident's own (22.11, storeknow.py): those who
        /// live in a village then remember its closed stores as this census has them — they have lived there. The list
        /// of them is taken at the first census and kept (claudebots/store-looks-lived.json), so one added later starts
        /// with none; a village whose census is not there yet waits for it. Never again: no refresh.
        /// </summary>
        void LivedOnce()
        {
            if (livedDone) return;
            string file = Path.Combine(GamePaths.DataPath, "claudebots", "store-looks-lived.json");
            BotManager mgr = sapi.ModLoader.GetModSystem<BotManager>();
            if (mgr == null) return;
            JObject doc;
            bool changed = false;
            if (File.Exists(file)) doc = JObject.Parse(File.ReadAllText(file));
            else
            {
                var who = new JObject();
                if (File.Exists(boardPath) && JObject.Parse(File.ReadAllText(boardPath))["members"] is JObject members)
                    foreach (var kv in members)
                    {
                        int id;
                        int? village = (int?)(kv.Value as JObject)?["village"];
                        if (village.HasValue && int.TryParse(kv.Key, out id)) who[kv.Key] = "village-" + village.Value;
                    }
                doc = new JObject { ["t"] = Math.Round(Now(), 1), ["waiting"] = who };
                changed = true;
            }
            var waiting = doc["waiting"] as JObject;
            if (waiting != null)
                foreach (JProperty w in new List<JProperty>(waiting.Properties()))
                {
                    if (!areas.TryGetValue((string)w.Value, out JObject area)) continue;
                    List<JObject> rows = LivedRows(area);
                    bool found = false;
                    foreach (ClaudeBotSystem b in mgr.Bots)
                    {
                        if (b.JournalId.ToString() != w.Name) continue;
                        found = true;
                        int n = b.RememberLived(rows);
                        sapi.Logger.Notification("[ClaudeBot] " + b.JournalName + " has lived in " + w.Value + ": remembers " + n + " closed stores as they are");
                    }
                    if (!found) continue;           // not among the bots now: the snapshot is spent only when one has it
                    w.Remove();
                    changed = true;
                }
            if (changed)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                File.WriteAllText(file, doc.ToString(Formatting.None));
            }
            livedDone = waiting == null || waiting.Count == 0;
        }

        /// <summary>The closed stores of an area (and its barrels, which the census lists as objects) as looks.</summary>
        static List<JObject> LivedRows(JObject area)
        {
            var rows = new List<JObject>();
            if (area["stores"] is JArray stores)
                foreach (JToken t in stores)
                {
                    string kind = (string)t["kind"];
                    if (kind == "pile" || kind == "wall" || kind == "rack" || kind == "moldrack" || kind == "shelf"
                        || kind == "display" || kind == "displaycase" || !(t["pos"] is JArray)) continue;      // in sight: no look of it
                    var row = new JObject
                    {
                        ["t"] = t["seen"] ?? area["t"], ["pos"] = t["pos"], ["block"] = t["block"],
                        ["items"] = t["items"] ?? new JObject(), ["free"] = t["free"], ["slots"] = t["slots"], ["lived"] = true
                    };
                    if (t["food"] != null) row["food"] = t["food"];
                    rows.Add(row);
                }
            if (area["objects"] is JArray objects)
                foreach (JToken t in objects)
                {
                    if (!((string)t["block"] ?? "").StartsWith("barrel") || !(t["contents"] is JArray contents)) continue;
                    var items = new JObject();
                    foreach (JToken c in contents)
                    {
                        string code = (string)c["code"];
                        items[code] = ((int?)items[code] ?? 0) + (int)c["n"];
                    }
                    rows.Add(new JObject
                    {
                        ["t"] = t["seen"] ?? area["t"], ["pos"] = t["pos"], ["block"] = t["block"], ["items"] = items,
                        ["free"] = t["free"], ["slots"] = t["slots"], ["lived"] = true
                    });
                }
            return rows;
        }

        /// <summary>A store and what lies in it: {pos, kind, slots, free, items: {code: n}}; null for anything else.</summary>
        JObject Store(BlockEntity be)
        {
            IInventory inv = null;
            string kind;
            if (be is BlockEntityToolrack)
            {
                // A wall rack is no container: its four hooks are its field «inventory» (the hammer and tongs over the
                // forge, the saws in the workshop — what a resident looks for first).
                if (rackInvField == null)
                    rackInvField = typeof(BlockEntityToolrack).GetField("inventory", System.Reflection.BindingFlags.Instance
                        | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic);
                inv = rackInvField == null ? null : rackInvField.GetValue(be) as IInventory;
                kind = "rack";
            }
            else if (be is BlockEntityPitKiln || (be.Block?.Code?.Path ?? "").StartsWith("pitkiln"))
            {
                // A pit kiln is the game's ground storage too, but a work, not a store: its raw pots, straw, sticks and
                // firewood are a firing (25.10 «Железный Брод»: Мирослав's kiln listed as the village's only store).
                return null;
            }
            else if (be is BlockEntityGroundStorage gs)
            {
                inv = gs.Inventory;
                kind = gs.StorageProps != null && gs.StorageProps.Layout == EnumGroundStorageLayout.WallHalves ? "wall" : "pile";
            }
            else
            {
                if (!(be is BlockEntityContainer bc)) return null;
                string n = be.GetType().Name;
                // The mold rack in the floor holds the casting molds (14.10 Михаил asked a player where the hammer mold
                // was: the census never listed the rack).
                if (!(be is BlockEntityGenericTypedContainer || be is BlockEntityCrate || n.Contains("Chest") || n.Contains("Basket")
                      || n.Contains("StorageVessel") || n.Contains("Trunk") || n.Contains("MoldRack"))) return null;     // not barrels, pots, querns
                inv = bc.Inventory;
                kind = n.Contains("MoldRack") ? "moldrack" : be.Block?.Code?.Path ?? n;
                int dash = kind.IndexOf('-');
                if (dash > 0) kind = kind.Substring(0, dash);
            }
            if (inv == null) return null;
            bool moldsOnly = kind == "moldrack";
            var items = new JObject();
            var food = new JArray();        // perishing food and meals stack by stack: freshness, servings, seal (foodbudget.py)
            int free = 0;
            for (int i = 0; i < inv.Count; i++)
            {
                ItemSlot sl = inv[i];
                if (sl == null) continue;
                if (sl.Empty)
                {
                    free++;
                    continue;
                }
                string code = sl.Itemstack.Collectible.Code.ToShortString();
                items[code] = ((int?)items[code] ?? 0) + sl.StackSize;
                var fj = new JObject { ["code"] = code, ["n"] = sl.StackSize };
                if (FoodInfo.Add(fj, sl.Itemstack)) food.Add(fj);
            }
            if (kind == "pile" && items.Count == 0) return null;
            var row = new JObject
            {
                ["pos"] = new JArray(be.Pos.X, be.Pos.Y, be.Pos.Z), ["kind"] = kind, ["block"] = be.Block?.Code?.ToShortString(),
                ["slots"] = inv.Count, ["free"] = moldsOnly ? 0 : free, ["items"] = items      // a mold rack takes only molds
            };
            if (food.Count > 0) row["food"] = food;
            if (kind == "pile" && ClaudeBotSystem.InCharcoalPit(sapi.World, be.Pos)) row["pit"] = true;      // a charcoal pit's wood: not to be taken (stocks.py)
            return row;
        }

        /// <summary>What each player online carries: hotbar and backpack (the bags and what is in them).</summary>
        JArray Players()
        {
            var arr = new JArray();
            foreach (IPlayer p in sapi.World.AllOnlinePlayers)
            {
                if (p?.Entity == null || p.InventoryManager == null) continue;
                var items = new JObject();
                foreach (string name in new[] { "hotbar", "backpack" })
                {
                    IInventory inv = p.InventoryManager.GetOwnInventory(name);
                    if (inv == null) continue;
                    for (int i = 0; i < inv.Count; i++)
                    {
                        ItemSlot sl = inv[i];
                        if (sl == null || sl.Empty) continue;
                        if (name == "backpack" && i < 4) continue;          // the bags themselves
                        string code = sl.Itemstack.Collectible.Code.ToShortString();
                        items[code] = ((int?)items[code] ?? 0) + sl.StackSize;
                    }
                }
                var pos = p.Entity.ServerPos;
                arr.Add(new JObject
                {
                    ["name"] = p.PlayerName, ["pos"] = new JArray(Math.Round(pos.X, 1), Math.Round(pos.Y, 1), Math.Round(pos.Z, 1)),
                    ["t"] = Math.Round(Now(), 1), ["items"] = items
                });
            }
            return arr;
        }
    }
}
