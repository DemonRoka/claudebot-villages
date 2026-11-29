using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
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
    /// Household events (21.11, package 3 of docs/world-events-catalog.md: E3, C5/C6, E1; docs/household-events.md):
    /// what a player at that place would notice, as notices in each resident's own events.jsonl
    /// ({"type": "notice", "what": crop|stock|storm, "household": true, …}), soul or not:
    ///   crop  — beds of a field turned ripe or withered (deadcrop) since the census's last look, one per field and crop;
    ///   stock — a kept animal born (the game marks a newborn «origin: reproduction»), died in its pen, or gone from it
    ///           (fewer of a kind in the pen at two looks running, and no death there);
    ///   storm — the temporal storm's stage changed: approaching, imminent, raging, waning, over.
    /// Who learns (no shared knowledge: each its own events, once): the residents of the place (a village, the base) where
    /// it happened that are near it (a field 32 m, a pen 24 m) or whose work it is (the plot's or the pit's resident) —
    /// no village-wide knowledge; one who is away hears it when it comes near within the news's hour. The storm: every
    /// resident in the world, once a stage (everyone feels it). A store's shortage or rot is not here (decision 21.11:
    /// a resident learns of it only when it opens that store itself — the store journal's business).
    /// Cost: no scan of its own — the census (once a minute) already walks the place's block entities, the farmland among
    /// them (one block read above each bed); the fields and pens: the board and the zones read once a minute; the pens:
    /// one entity query a pen a minute; the news: a distance check a resident a news every 5 s; the storm: one read every
    /// 5 s; births and deaths: the game's events, a few lines each.
    /// </summary>
    public partial class StoreCensus
    {
        const double FieldNearR = 32, PenNearR = 24;
        const double NewsKeep = 3600;           // s: a news waits this long for the residents away to come near
        const double BirthBatch = 20;           // s: the young of one litter, one hatch, told together
        const double PenEvery = 45;             // s: a pen looked at no oftener (its «two looks running» a minute apart)

        class News
        {
            public string Key, What;
            public PlaceHit Place;              // null: everyone (the storm)
            public Vec3d Pos;
            public int[] Box;                   // x1, z1, x2, z2 (a field, a pen), or null: Pos
            public double R;                    // near within; 0: anywhere in the place
            public HashSet<int> Keepers = new HashSet<int>(), Told = new HashSet<int>(), Skip = new HashSet<int>();
            public JObject Ev;
            public double T, Until, Quiet;      // Quiet: not told before (a litter gathered first)
        }

        class Field
        {
            public string Key, Name;
            public int[] Box;                   // x1, z1, x2, z2
            public int Keeper;
            public string Place;
        }

        class Pen
        {
            public string Key, Name, Kind;      // kind: zone, pit
            public int[] Box;                   // x1, y1, z1, x2, y2, z2
            public int Keeper;
            public PlaceHit Place;
            public Dictionary<long, string> Own;            // its own animals: id → kind (null: not looked at yet)
            public HashSet<long> Before = new HashSet<long>();  // who was in it at the look before (a newcomer is its own at two looks)
            public Dictionary<long, int> Missed = new Dictionary<long, int>();    // its own not found: at how many looks running
            public double LookedAt = -1e9;
        }

        class Bed
        {
            public string Crop;
            public bool Ripe, Dead;
        }

        readonly List<News> news = new List<News>();
        readonly Dictionary<long, Bed> beds = new Dictionary<long, Bed>();
        readonly Dictionary<string, JObject> bedBatch = new Dictionary<string, JObject>();
        List<Field> fields = new List<Field>();
        readonly Dictionary<string, Pen> pens = new Dictionary<string, Pen>();
        string stormStage;
        double houseShapesAt = -1e9;
        long houseTold, bedsRead, penLooks, ledAway;
        double houseMs, houseSince = Now();

        static long BedKey(BlockPos p) => ((long)p.X << 36) ^ ((long)(p.Y & 0xFFF) << 24) ^ (p.Z & 0xFFFFFF);

        void HouseholdStart(ICoreServerAPI api)
        {
            api.Event.OnEntitySpawn += e => Safe("household, birth", () => Born(e));
            api.Event.OnEntityDeath += (e, src) => Safe("household, death", () => StockDied(e, src));
        }

        // ---- the news: kept, merged, told ----

        News AddNews(string key, string what, PlaceHit place, Vec3d pos, int[] box, double r, JObject ev)
        {
            // A later piece merges into a news nobody has heard yet; once told to someone, it is news of its own (else those
            // told would never hear of the beds that ripened since).
            foreach (News n in news)
                if (n.Key == key && Now() < n.Until && n.Told.Count == 0)
                {
                    n.Until = Now() + NewsKeep;
                    Merge(n.Ev, ev);
                    return n;
                }
            var nw = new News { Key = key, What = what, Place = place, Pos = pos, Box = box, R = r, Ev = ev, T = Now(), Until = Now() + NewsKeep };
            news.Add(nw);
            sapi.Logger.Notification("[ClaudeBot] household: {0}", ev.ToString(Formatting.None));
            return nw;
        }

        /// <summary>A later piece of the same news into it: counts summed, places added (at most 8).</summary>
        static void Merge(JObject into, JObject add)
        {
            if (into["n"] != null && add["n"] != null) into["n"] = (int)into["n"] + (int)add["n"];
            if (into["at"] is JArray at && add["at"] is JArray more)
                foreach (JToken t in more) if (at.Count < 8) at.Add(t.DeepClone());
        }

        /// <summary>Every 5 s: the storm looked at, each news told to the residents it is for that are near now.</summary>
        void HouseholdTick()
        {
            var sw = System.Diagnostics.Stopwatch.StartNew();
            try
            {
                TellNews();
            }
            finally
            {
                houseMs += sw.Elapsed.TotalMilliseconds;
            }
        }

        void TellNews()
        {
            // The places (the journal's), then the fields and pens, once a minute even when nothing asked where a cell is.
            if (Now() - shapesAt > 60) RefreshShapes();
            if (Now() - houseShapesAt > 60)
            {
                houseShapesAt = Now();
                Safe("household, places", ReadHouseShapes);
            }
            Safe("household, storm", StormLook);
            double now = Now();
            news.RemoveAll(n => now >= n.Until);
            if (news.Count == 0) return;
            BotManager mgr = sapi.ModLoader.GetModSystem<BotManager>();
            if (mgr == null) return;
            foreach (ClaudeBotSystem b in mgr.Bots)
            {
                int id = b.JournalId;
                Entity body = b.Body;
                if (id <= 0 || body == null || !body.Alive || b.Def == null || b.Def.Dead || body.ServerPos.Dimension != 0) continue;
                Vec3d at = body.ServerPos.XYZ;
                foreach (News n in news)
                {
                    if (now < n.Quiet || n.Told.Contains(id) || n.Skip.Contains(id)) continue;
                    // The place as the board has it now (who moved in or out since the news; the shapes are made anew each minute).
                    if (n.Place != null) n.Place = PlaceByKey(n.Place.Key) ?? n.Place;
                    if (n.Place != null && !n.Place.Has(id)) continue;
                    double d = Away(n, at);
                    // Near it, or its own plot or pit; the storm — everyone. No village-wide knowledge.
                    bool tell = n.Place == null || n.Keepers.Contains(id) || d <= n.R;
                    if (!tell) continue;
                    n.Told.Add(id);
                    houseTold++;
                    b.HouseNews(n.Ev, n.Pos == null ? -1 : d, n.Keepers.Contains(id));
                }
            }
        }

        /// <summary>How far a resident is from a news: from the field's or pen's edge, else from its place.</summary>
        static double Away(News n, Vec3d at)
        {
            if (n.Box != null)
            {
                double dx = Math.Max(0, Math.Max(n.Box[0] - at.X, at.X - (n.Box[2] + 1)));
                double dz = Math.Max(0, Math.Max(n.Box[1] - at.Z, at.Z - (n.Box[3] + 1)));
                double dy = n.Pos == null ? 0 : Math.Max(0, Math.Abs(at.Y - n.Pos.Y) - 4);
                return Math.Sqrt(dx * dx + dz * dz + dy * dy);
            }
            return n.Pos == null ? 0 : at.DistanceTo(n.Pos);
        }

        // ---- the places' fields and pens (once a minute, after the journal's places) ----

        /// <summary>The board (claudebots/village.json) and the zones' registry read; nothing changes when the board cannot be read.</summary>
        void ReadHouseShapes()
        {
            if (!File.Exists(boardPath)) return;
            JObject board = JObject.Parse(File.ReadAllText(boardPath));
            string zp = Path.Combine(GamePaths.DataPath, "claudebots", "zones", "registry.json");
            JObject zones = File.Exists(zp) ? JObject.Parse(File.ReadAllText(zp)) : null;
            HouseShapes(board, zones);
        }

        /// <summary>From the board and the zones: the fields (plots, garden zones) and the pens (husbandry zones, pit traps).</summary>
        void HouseShapes(JObject board, JObject zones)
        {
            var fl = new List<Field>();
            var seenPens = new HashSet<string>();
            if (board?["villages"] is JArray vs)
                foreach (JToken t in vs)
                {
                    if (!(t is JObject v) || !(v["plots"] is JArray plots)) continue;
                    string place = "village-" + (string)v["id"];
                    foreach (JToken p in plots)
                        if (p["area"] is JArray a && a.Count == 4)
                            fl.Add(new Field
                            {
                                Key = "plot-" + (string)p["id"], Name = (string)p["name"], Keeper = (int?)p["bot"] ?? 0, Place = place,
                                Box = new[] { Math.Min((int)a[0], (int)a[2]), Math.Min((int)a[1], (int)a[3]), Math.Max((int)a[0], (int)a[2]), Math.Max((int)a[1], (int)a[3]) }
                            });
                }
            if (board?["plots"] is JArray basePlots)
                foreach (JToken p in basePlots)
                    if (p["area"] is JArray a && a.Count == 4)
                        fl.Add(new Field
                        {
                            Key = "plot-" + (string)p["id"], Name = (string)p["name"], Keeper = (int?)p["bot"] ?? 0, Place = "base",
                            Box = new[] { Math.Min((int)a[0], (int)a[2]), Math.Min((int)a[1], (int)a[3]), Math.Max((int)a[0], (int)a[2]), Math.Max((int)a[1], (int)a[3]) }
                        });
            if (zones?["zones"] is JObject zs)
                foreach (var kv in zs)
                {
                    if (!(kv.Value is JObject z) || (string)z["status"] == "removed" || (string)z["status"] == "dropped" || !(z["boxes"] is JArray boxes)) continue;
                    string kind = (string)z["kind"];
                    if (kind != "garden" && kind != "husbandry") continue;
                    int? vid = (int?)z["place"];
                    string place = vid.HasValue ? "village-" + vid.Value : "base";
                    int x1 = int.MaxValue, y1 = int.MaxValue, z1 = int.MaxValue, x2 = int.MinValue, y2 = int.MinValue, z2 = int.MinValue;
                    foreach (JToken b in boxes)
                        if (b is JArray q && q.Count == 6)
                        {
                            x1 = Math.Min(x1, Math.Min((int)q[0], (int)q[3])); x2 = Math.Max(x2, Math.Max((int)q[0], (int)q[3]));
                            y1 = Math.Min(y1, Math.Min((int)q[1], (int)q[4])); y2 = Math.Max(y2, Math.Max((int)q[1], (int)q[4]));
                            z1 = Math.Min(z1, Math.Min((int)q[2], (int)q[5])); z2 = Math.Max(z2, Math.Max((int)q[2], (int)q[5]));
                        }
                    if (x1 > x2) continue;
                    if (kind == "garden") fl.Add(new Field { Key = "zone-" + kv.Key, Name = (string)z["name"], Place = place, Box = new[] { x1, z1, x2, z2 } });
                    else
                    {
                        string key = "zone-" + kv.Key;
                        seenPens.Add(key);
                        Pen pen = PenOf(key, (string)z["name"], "zone", 0, new[] { x1, y1, z1, x2, y2, z2 });
                        pen.Place = PlaceByKey(place);
                    }
                }
            // The pit traps a resident dug (Livestock.cs, claudebots/pittraps.json): the pit is the pen of what fell in.
            foreach (var kv in ClaudeBotSystem.PitRows())
            {
                int[] box = ClaudeBotSystem.PitBox(kv.Value);
                if (box == null) continue;
                string key = "pit-" + kv.Key;
                seenPens.Add(key);
                Pen pen = PenOf(key, null, "pit", (int?)kv.Value["bot"] ?? 0, box);
                pen.Place = PlaceAt(new BlockPos((box[0] + box[3]) / 2, box[1], (box[2] + box[5]) / 2, 0));
            }
            foreach (string k in new List<string>(pens.Keys)) if (!seenPens.Contains(k)) pens.Remove(k);
            fields = fl;
        }

        Pen PenOf(string key, string name, string kind, int keeper, int[] box)
        {
            if (!pens.TryGetValue(key, out Pen p) || !JToken.DeepEquals(new JArray(p.Box), new JArray(box)))
                pens[key] = p = new Pen { Key = key, Box = box };
            p.Name = name;
            p.Kind = kind;
            p.Keeper = keeper;
            return p;
        }

        PlaceHit PlaceByKey(string key)
        {
            foreach (PlaceShape s in shapes) if (s.Hit.Key == key) return s.Hit;
            return null;
        }

        Field FieldAt(BlockPos p)
        {
            foreach (Field f in fields)
                if (p.X >= f.Box[0] && p.X <= f.Box[2] && p.Z >= f.Box[1] && p.Z <= f.Box[3]) return f;
            return null;
        }

        Pen PenAt(Vec3d p)
        {
            foreach (Pen pen in pens.Values)
            {
                int[] b = pen.Box;
                if (p.X >= b[0] && p.X < b[3] + 1 && p.Y >= b[1] - 1 && p.Y < b[4] + 2 && p.Z >= b[2] && p.Z < b[5] + 1) return pen;
            }
            return null;
        }

        static JObject HouseEv(string what) => new JObject { ["what"] = what, ["household"] = true };

        // ---- E3: the beds (the census walks the farmland anyway) ----

        /// <summary>A bed the census saw: what grows on it against the last look; ripe or withered since — into this look's batch.</summary>
        void BedSeen(BlockEntityFarmland be)
        {
            bedsRead++;
            Block up = sapi.World.BlockAccessor.GetBlock(be.Pos.UpCopy());
            var now = new Bed();
            if (up != null && up.CropProps != null)
            {
                now.Crop = CropOf(up);
                now.Ripe = be.GetCropStage(up) >= up.CropProps.GrowthStages;
            }
            else if (up is BlockDeadCrop) now.Dead = true;
            long key = BedKey(be.Pos);
            beds.TryGetValue(key, out Bed was);
            if (now.Dead && was != null) now.Crop = was.Crop;        // (what died: what grew there)
            beds[key] = now;
            if (was == null) return;                                // first look: how it is, not news
            string state = null;
            if (now.Ripe && !was.Ripe && was.Crop != null && was.Crop == now.Crop) state = "ripe";
            else if (now.Dead && !was.Dead && was.Crop != null) state = "dead";
            if (state == null) return;
            PlaceHit place = PlaceAt(be.Pos);
            if (place == null) return;
            Field f = FieldAt(be.Pos);
            string fk = f != null ? f.Key : "cell-" + FloorDiv(be.Pos.X, 16) + "," + FloorDiv(be.Pos.Z, 16);
            string bk = place.Key + "|" + fk + "|" + state + "|" + now.Crop;
            if (!bedBatch.TryGetValue(bk, out JObject batch))
            {
                bedBatch[bk] = batch = HouseEv("crop");
                batch["state"] = state;
                batch["crop"] = now.Crop;
                batch["n"] = 0;
                batch["at"] = new JArray();
                batch["box"] = new JArray(be.Pos.X, be.Pos.Z, be.Pos.X, be.Pos.Z);
                if (f != null && !string.IsNullOrEmpty(f.Name)) batch["field"] = f.Name;
                if (f != null) batch["fieldKey"] = f.Key;
                if (f != null && f.Keeper > 0) batch["keeper"] = f.Keeper;
                batch["_place"] = place.Key;
            }
            batch["n"] = (int)batch["n"] + 1;
            var at = (JArray)batch["at"];
            if (at.Count < 8) at.Add(new JArray(be.Pos.X, be.Pos.Y, be.Pos.Z));
            var bx = (JArray)batch["box"];
            bx[0] = Math.Min((int)bx[0], be.Pos.X); bx[1] = Math.Min((int)bx[1], be.Pos.Z);
            bx[2] = Math.Max((int)bx[2], be.Pos.X); bx[3] = Math.Max((int)bx[3], be.Pos.Z);
        }

        /// <summary>The crop's name from its block: crop-turnip-5 → turnip.</summary>
        static string CropOf(Block b)
        {
            string p = b.Code?.Path ?? "";
            string[] parts = p.Split('-');
            return parts.Length >= 2 ? parts[1] : p;
        }

        /// <summary>After a census: each field's ripe and withered beds as one news (the field's whole box for «near»).</summary>
        void BedsDone()
        {
            foreach (var kv in bedBatch)
            {
                JObject ev = kv.Value;
                PlaceHit place = PlaceByKey((string)ev["_place"]);
                ev.Remove("_place");
                if (place == null) continue;
                var bx = (JArray)ev["box"];
                int[] box = { (int)bx[0], (int)bx[1], (int)bx[2], (int)bx[3] };
                string fk = (string)ev["fieldKey"];
                if (fk != null)
                    foreach (Field f in fields) if (f.Key == fk) box = f.Box;
                JArray first = (JArray)((JArray)ev["at"])[0];
                var pos = new Vec3d((box[0] + box[2]) / 2.0 + 0.5, (int)first[1] + 1, (box[1] + box[3]) / 2.0 + 0.5);
                ev["pos"] = new JArray((int)pos.X, (int)pos.Y, (int)pos.Z);
                ev.Remove("box");
                ev.Remove("fieldKey");
                News n = AddNews("crop|" + kv.Key, "crop", place, pos, box, FieldNearR, ev);
                if (ev["keeper"] != null) n.Keepers.Add((int)ev["keeper"]);
            }
            bedBatch.Clear();
            if (beds.Count > 20000) beds.Clear();       // (fields gone, worlds changed: start the look afresh)
        }

        // ---- C5/C6: the pens ----

        const double LedR = 128;                // m: one of a pen's own found alive within this of it (or on a rope) was led off, not lost

        static bool Kept(Entity e) => e is EntityAgent && e.Alive && !(e is EntityPlayer) && !(e is EntityPlayerBot) && !(e is EntityTrader)
                                      && e.Code != null && !ClaudeBotSystem.IsHostile(e.Code.Path);

        /// <summary>
        /// One the village keeps, not a wild one that came in: caught in a pit trap (the pit is its pen, Livestock.cs), bred
        /// (generation over 0, the game's own count of births in captivity), owned or on a rope (the game's «ownedby»,
        /// «clothIds»), or newborn.
        /// </summary>
        static bool Keepable(Entity e, Pen pen)
        {
            if (!Kept(e)) return false;
            if (pen.Kind == "pit") return true;
            var wa = e.WatchedAttributes;
            if (wa != null && (wa.GetInt("generation", 0) > 0 || wa.HasAttribute("ownedby") || wa.HasAttribute("clothIds"))) return true;
            return e.Attributes != null && e.Attributes.GetString("origin") == "reproduction";
        }

        static string KindOf(Entity e)
        {
            string p = e.Code?.Path ?? "?";
            int dash = p.IndexOf('-');
            return dash > 0 ? p.Substring(0, dash) : p;
        }

        /// <summary>Every chunk the pen's box touches is loaded (a pen over several chunks: all of them, not its corners only).</summary>
        bool Loaded(int[] b)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize;
            for (int cx = FloorDiv(b[0], cs); cx <= FloorDiv(b[3], cs); cx++)
                for (int cz = FloorDiv(b[2], cs); cz <= FloorDiv(b[5], cs); cz++)
                    for (int cy = FloorDiv(b[1] - 1, cs); cy <= FloorDiv(b[4] + 1, cs); cy++)
                        if (ba.GetChunk(cx, cy, cz) == null) return false;
            return true;
        }

        /// <summary>Once a minute (with the census): who is in each pen whose chunks are loaded; one of its own missing at two looks running is gone.</summary>
        void PensLook()
        {
            var sw = System.Diagnostics.Stopwatch.StartNew();
            try
            {
                LookPens();
            }
            finally
            {
                houseMs += sw.Elapsed.TotalMilliseconds;
            }
        }

        void LookPens()
        {
            foreach (Pen pen in pens.Values)
            {
                int[] b = pen.Box;
                if (pen.Place == null || !Loaded(b)) continue;      // not loaded: no look, nothing missed
                // A look asked for now (a resident's «склады обновить» runs the census twice in seconds): «two looks running»
                // stays a minute apart.
                if (Now() - pen.LookedAt < PenEvery) continue;
                pen.LookedAt = Now();
                penLooks++;
                Entity[] inIt = sapi.World.GetEntitiesInsideCuboid(new BlockPos(b[0], b[1] - 1, b[2], 0), new BlockPos(b[3] + 1, b[4] + 2, b[5] + 1, 0), Kept)
                                ?? new Entity[0];
                var here = new HashSet<long>();
                if (pen.Own == null)
                {
                    // The first look: its own are what it holds that the village keeps — not news.
                    pen.Own = new Dictionary<long, string>();
                    foreach (Entity e in inIt)
                    {
                        here.Add(e.EntityId);
                        if (Keepable(e, pen)) pen.Own[e.EntityId] = KindOf(e);
                    }
                    pen.Before = here;
                    continue;
                }
                foreach (Entity e in inIt)
                {
                    here.Add(e.EntityId);
                    pen.Missed.Remove(e.EntityId);
                    // A newcomer the village keeps (brought in, led back) is the pen's own once it is there at two looks running.
                    if (!pen.Own.ContainsKey(e.EntityId) && pen.Before.Contains(e.EntityId) && Keepable(e, pen)) pen.Own[e.EntityId] = KindOf(e);
                }
                pen.Before = here;
                var gone = new Dictionary<string, int>();
                foreach (var kv in new List<KeyValuePair<long, string>>(pen.Own))
                {
                    if (here.Contains(kv.Key)) continue;
                    int missed = (pen.Missed.TryGetValue(kv.Key, out int m) ? m : 0) + 1;
                    if (missed < 2)
                    {
                        pen.Missed[kv.Key] = missed;        // missing once: may stand at the fence's edge — looked at again
                        continue;
                    }
                    pen.Missed.Remove(kv.Key);
                    pen.Own.Remove(kv.Key);
                    // Alive and about — led out on a rope, put in another pen, wandered a little off: no loss, no news.
                    Entity e = sapi.World.GetEntityById(kv.Key);
                    if (e != null && e.Alive && e.ServerPos.Dimension == 0
                        && (e.WatchedAttributes?.HasAttribute("clothIds") == true
                            || e.ServerPos.XYZ.DistanceTo((b[0] + b[3]) / 2.0 + 0.5, b[1], (b[2] + b[5]) / 2.0 + 0.5) <= LedR))
                    {
                        ledAway++;
                        continue;
                    }
                    gone[kv.Value] = (gone.TryGetValue(kv.Value, out int g) ? g : 0) + 1;
                }
                foreach (var kv in gone) TellPen(pen, "gone|" + kv.Key, PenEv(pen, "gone", kv.Key, kv.Value), 0);
            }
        }

        JObject PenEv(Pen pen, string state, string kind, int n)
        {
            JObject ev = HouseEv("stock");
            ev["state"] = state;
            ev["animal"] = kind;
            ev["n"] = n;
            ev["pen"] = pen.Kind;
            if (!string.IsNullOrEmpty(pen.Name)) ev["penName"] = pen.Name;
            int[] b = pen.Box;
            ev["pos"] = new JArray((b[0] + b[3]) / 2, b[1], (b[2] + b[5]) / 2);
            return ev;
        }

        News TellPen(Pen pen, string what, JObject ev, double quiet)
        {
            int[] b = pen.Box;
            var pos = new Vec3d((b[0] + b[3]) / 2.0 + 0.5, b[1], (b[2] + b[5]) / 2.0 + 0.5);
            News n = AddNews("stock|" + pen.Key + "|" + what, "stock", pen.Place, pos, new[] { b[0], b[2], b[3], b[5] }, PenNearR, ev);
            if (pen.Keeper > 0) n.Keepers.Add(pen.Keeper);
            if (quiet > 0 && n.T >= Now() - 1) n.Quiet = Now() + quiet;
            return n;
        }

        /// <summary>A newborn (the game's «origin: reproduction»: a birth, a chick out of the hen box) in a pen or in a place.</summary>
        void Born(Entity e)
        {
            if (!(e is EntityAgent) || e is EntityPlayer || e.Attributes == null || e.Attributes.GetString("origin") != "reproduction") return;
            Vec3d p = e.ServerPos.XYZ;
            Pen pen = PenAt(p);
            if (pen != null && pen.Place != null)
            {
                // Born here: the pen's own at once (not after two looks as a newcomer).
                if (pen.Own != null) pen.Own[e.EntityId] = KindOf(e);
                JObject ev = PenEv(pen, "born", KindOf(e), 1);
                ev["code"] = e.Code?.ToShortString();
                TellPen(pen, "born|" + KindOf(e), ev, BirthBatch);
                return;
            }
            PlaceHit place = PlaceAt(e.ServerPos.AsBlockPos);
            if (place == null) return;
            JObject loose = HouseEv("stock");
            loose["state"] = "born";
            loose["animal"] = KindOf(e);
            loose["code"] = e.Code?.ToShortString();
            loose["n"] = 1;
            loose["pos"] = new JArray((int)p.X, (int)p.Y, (int)p.Z);
            News n = AddNews("stock|" + place.Key + "|born|" + KindOf(e) + "|" + FloorDiv((int)p.X, 16) + "," + FloorDiv((int)p.Z, 16),
                             "stock", place, p, null, PenNearR, loose);
            if (n.T >= Now() - 1) n.Quiet = Now() + BirthBatch;
        }

        /// <summary>
        /// One of a pen's own died in it (not one that only grew up: that is no death; not a wild one that came in); the cause
        /// without a person's name. One of its own that died elsewhere is only taken off its list.
        /// </summary>
        void StockDied(Entity e, DamageSource src)
        {
            if (!(e is EntityAgent) || e is EntityPlayer || e is EntityPlayerBot) return;
            Pen pen = null;
            foreach (Pen p in pens.Values)
                if (p.Own != null && p.Own.Remove(e.EntityId))
                {
                    pen = p;
                    p.Missed.Remove(e.EntityId);
                }
            if (pen == null || pen.Place == null || PenAt(e.ServerPos.XYZ) != pen) return;
            string k = KindOf(e);
            JObject ev = PenEv(pen, "died", k, 1);
            ev["code"] = e.Code?.ToShortString();
            Entity by = src?.GetCauseEntity();
            if (by is EntityPlayerBot) ev["cause"] = "resident";        // slaughtered by one of the residents
            else if (by is EntityPlayer) ev["cause"] = "player";
            else if (by != null)
            {
                ev["cause"] = "beast";
                ev["byCode"] = by.Code?.ToShortString();
            }
            else if (src != null) ev["cause"] = src.Type.ToString().ToLowerInvariant();
            News n = TellPen(pen, "died|" + k + "|" + Math.Floor(Now() / 60), ev, 10);     // (a fox in the hen pit: the deaths of a minute in one)
            // The one who killed it knows: no news to it.
            if (by is EntityPlayerBot)
                foreach (ClaudeBotSystem b in sapi.ModLoader.GetModSystem<BotManager>()?.Bots ?? new ClaudeBotSystem[0])
                    if (b.Body == by) n.Skip.Add(b.JournalId);
        }

        // ---- E1: the temporal storm ----

        /// <summary>The storm's stage now; a change (after the first look) is news to every resident, once a stage.</summary>
        void StormLook()
        {
            var stab = sapi.ModLoader.GetModSystem<SystemTemporalStability>();
            TemporalStormRunTimeData d = stab?.StormData;
            if (d == null) return;
            string stage = d.nowStormActive ? (d.stormDayNotify == -1 ? "waning" : "raging")
                         : d.stormDayNotify == 0 ? "imminent" : d.stormDayNotify == 1 ? "approaching" : "calm";
            if (stage == stormStage) return;
            string was = stormStage;
            stormStage = stage;
            if (was == null) return;                    // the first look: how it is, not news
            if (stage == "calm" && was != "raging" && was != "waning") return;
            JObject ev = HouseEv("storm");
            ev["stage"] = stage == "calm" ? "over" : stage;
            ev["strength"] = d.nextStormStrength.ToString().ToLowerInvariant();
            double days = d.nowStormActive ? d.stormActiveTotalDays - sapi.World.Calendar.TotalDays : d.nextStormTotalDays - sapi.World.Calendar.TotalDays;
            if (stage != "calm") ev["hours"] = Math.Round(Math.Max(0, days) * sapi.World.Calendar.HoursPerDay, 1);
            news.RemoveAll(n => n.What == "storm");
            News nw = AddNews("storm|" + stage, "storm", null, null, null, 0, ev);
            nw.Until = Now() + 6 * 3600;                // a resident out of the world hears it when it comes back during the stage
        }

        /// <summary>For the senses order and the log: what the household layer did.</summary>
        internal string HouseholdText()
        {
            int penKnown = 0;
            foreach (Pen p in pens.Values) if (p.Own != null) penKnown++;
            return "household: news " + news.Count + ", told " + houseTold + ", beds read " + bedsRead + " (known " + beds.Count + "), fields "
                   + fields.Count + ", pens " + pens.Count + " (looked " + penKnown + ", looks " + penLooks + "), led away " + ledAway + ", storm " + (stormStage ?? "?")
                   + ", ms spent (news, storm, pens) " + Math.Round(houseMs, 1) + " in " + Math.Round((Now() - houseSince) / 60, 1) + " min";
        }
    }

    public partial class ClaudeBotSystem
    {
        /// <summary>A household news for this resident (StoreCensus.HouseholdTick): a notice past the per-minute limit (told once, never dropped).</summary>
        internal void HouseNews(JObject ev, double d, bool keeper)
        {
            try
            {
                if (bot == null || !bot.Alive) return;
                JObject e = NoticeEv((string)ev["what"]);
                foreach (var kv in ev) if (kv.Key != "what" && !kv.Key.StartsWith("_")) e[kv.Key] = kv.Value.DeepClone();
                if (d >= 0) e["d"] = Math.Round(d, 1);
                if (keeper) e["mine"] = true;           // its plot, its pit
                e.Remove("keeper");
                Witnessed(e);
            }
            catch (Exception ex)
            {
                SenseFail("notice household", ex);
            }
        }

        internal static List<KeyValuePair<string, JObject>> PitRows()
        {
            PitsLoad();
            return new List<KeyValuePair<string, JObject>>(pitTraps);
        }

        /// <summary>A pit's floor cells as a box x1, y1, z1, x2, y2, z2 (its depth up), or null.</summary>
        internal static int[] PitBox(JObject row)
        {
            List<BlockPos> cells = PitCells(row);
            if (cells.Count == 0) return null;
            int x1 = int.MaxValue, y1 = int.MaxValue, z1 = int.MaxValue, x2 = int.MinValue, y2 = int.MinValue, z2 = int.MinValue;
            foreach (BlockPos c in cells)
            {
                x1 = Math.Min(x1, c.X); x2 = Math.Max(x2, c.X);
                y1 = Math.Min(y1, c.Y); y2 = Math.Max(y2, c.Y);
                z1 = Math.Min(z1, c.Z); z2 = Math.Max(z2, c.Z);
            }
            int depth = (int?)row["depth"] ?? 2;
            return new[] { x1, y1, z1, x2, y1 + depth - 1, z2 };
        }
    }
}
