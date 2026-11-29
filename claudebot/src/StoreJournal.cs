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
    /// The stores' live journal (21.11, docs/world-events-catalog.md A1–A3, A5, B1–B2, §11.2; docs/storage-journal.md): the
    /// census (Census.cs) no longer only looks once a minute — every store it walks is watched. Each watched inventory keeps
    /// a shadow (code, count) of its slots; a change of a slot (the game's SlotModified, or a re-read where the game changes
    /// a slot without telling: a pile on the ground, a rack, a shelf) is a delta, and the delta is put to whoever did it:
    ///   bot        — one of our residents, in its own tick (BotManager.EachBot sets Actor): never a theft;
    ///   player     — the one player who holds the window open (openedByPlayerGUIds), or, for a store with no window, the
    ///                player whose DidUseBlock at that place came in the same call (either order: the delta waits 1.5 s);
    ///   spoil      — a slot that turned to rot by itself; transition — another change of kind by itself (drying, curing);
    ///   auto       — none of these: a hopper, a chute, another mod, the admin.
    /// The deltas of one visit (a player from opening to closing, a resident's put, a while of rotting) are summed by code
    /// and written as one line to claudebots/worldlog.jsonl; the store's row in stores.json is looked at again at once
    /// (within a second) with a short «recent» list of what just changed. A player breaking a store is written with what
    /// it held (BreakBlock, before the block goes). A player breaking or placing a block in a village is written too, and
    /// reaches every resident of that village as a notice (Notices.cs PlayerChangedBlock).
    /// Who saw a player's deed: Witnesses (Witness.cs: residents within 12 m with a line to the player or the store), looked
    /// at when the visit begins, while it goes on and when it is written; the union goes into seen_by and their events.
    /// Work is done only on changes: no scan per tick; the watches are (re)made by the census each minute.
    /// </summary>
    public partial class StoreCensus
    {
        // ---- who acts now ----

        /// <summary>The resident whose tick runs now (BotManager.EachBot), or null. The game's ticks run on one thread.</summary>
        internal static ClaudeBotSystem Actor;

        /// <summary>The census of this server (one per world).</summary>
        internal static StoreCensus Me;

        /// <summary>
        /// Who of our residents sees a player's deed now (a store visit, a store broken): their bot ids (Witness.cs,
        /// docs/witnesses.md: alive, awake, within BotManager.StoreSeeR = 12 m of the store, a clear line to the player
        /// himself; by sight only — hearing is not enough for a theft, the user's rule 21.11). Only these learn the name:
        /// they go into the record's seen_by and get it as a notice (what=store|broke_store) with by. A visit gathers them
        /// at its start, while it goes on and at its end (Visit.Seen): one who looked away before the window closed saw it
        /// all the same.
        /// </summary>
        internal static int[] Witnesses(JObject ev)
        {
            var named = new HashSet<int>();
            Look(ev, named, null);
            var ids = new List<int>(named);
            ids.Sort();
            return ids.ToArray();
        }

        /// <summary>The player's body at a store (TEST seam: a sandbox without a client puts a stand-in here).</summary>
        internal static System.Func<string, Entity> PlayerBody = uid => Me?.sapi.World.PlayerByUid(uid)?.Entity;

        /// <summary>
        /// Who sees a player's deed at a store now: named — a line to the player (his name may be told); glimpsed — only a
        /// line to the store's cell (the player not found, gone, or hidden from it: someone at the store, no name).
        /// </summary>
        internal static void Look(JObject ev, HashSet<int> named, HashSet<int> glimpsed)
        {
            JArray p = ev?["pos"] as JArray;
            if (Me == null || p == null || p.Count < 3) return;
            BotManager mgr = Me.sapi.ModLoader.GetModSystem<BotManager>();
            if (mgr == null) return;
            var cell = new BlockPos((int)p[0], (int)p[1], (int)p[2], 0);
            string uid = (string)ev["uid"];
            Entity player = uid == null ? null : PlayerBody(uid);
            if (player != null && (player.ServerPos.Dimension != 0 || player.ServerPos.XYZ.DistanceTo(cell.X + 0.5, cell.Y + 0.5, cell.Z + 0.5) > 8))
                player = null;                  // (not at the store: only the store's cell is looked at)
            foreach (BotManager.Witnessing w in mgr.Witnesses(new Vec3d(cell.X + 0.5, cell.Y + 0.5, cell.Z + 0.5), 0, player, null, cell,
                         BotManager.StoreSeeR, 0, null))
            {
                if (w.SawMain) named?.Add(w.Bot.JournalId);
                else if (w.Seen) glimpsed?.Add(w.Bot.JournalId);
            }
        }

        const double SeenEvery = 2;             // s: the witnesses of a visit looked at again at most this often

        const double FlushEvery = 1;            // s: the journal's own tick
        const double PendingWait = 1.5;         // s: a windowless store's delta waits for the DidUseBlock of the same call
        const double UseActive = 10;            // s: after a player's use of a windowless store, its changes are theirs
        const double BotQuiet = 4, PlayerQuiet = 8, AutoQuiet = 20, VisitMax = 300;
        const int RecentMax = 40;
        const double RecentFor = 600;
        const long WorldLogMax = 3L * 1024 * 1024;   // then .old: two files ≥ 5000 lines
        const double BlockBatch = 10;           // s: a player's blocks of a kind in a village, in one line

        class Watch
        {
            public string Key, Block, Kind;
            public BlockPos Pos;
            public IInventory Inv;
            public InventoryBase IB;
            public string[] Codes;
            public int[] Ns;
            public Action<int> OnSlot;
            public OnInventoryClosedDelegate OnClosed;
            public int Gen;
            public bool Windowless, Broken;
            public string UsedUid, UsedName;
            public double UsedAt = -1e9;
        }

        class Visit
        {
            public string Who, Uid, Actor;      // actor: player, bot, auto, spoil, transition
            public int BotId;
            public Watch W;
            public readonly Dictionary<string, int> Net = new Dictionary<string, int>();
            public double First, Last;
            public bool Opened, Closed;
            public HashSet<string> Others;
            public HashSet<int> Seen;           // the residents who saw the player at some moment of the visit
            public HashSet<int> Glimpsed;       // ... who saw only the store's cell (someone there, no name)
            public double SeenAt = -1e9;
        }

        class Pending
        {
            public Watch W;
            public string Code;
            public int N;
            public double T;
        }

        /// <summary>A place (a village, the base) an event is in; Bots: the ids of its residents.</summary>
        internal class PlaceHit
        {
            public string Key, Name;
            public int VillageId;               // 0: the base
            public HashSet<int> Bots = new HashSet<int>();
            public HashSet<string> Players = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            public bool Has(int bot) => Bots.Contains(bot);
        }

        class PlaceShape
        {
            public PlaceHit Hit;
            public readonly List<int[]> Boxes = new List<int[]>();       // x1, y1, z1, x2, y2, z2
        }

        readonly Dictionary<string, Watch> watches = new Dictionary<string, Watch>();
        readonly Dictionary<string, Visit> visits = new Dictionary<string, Visit>();
        readonly List<Pending> pending = new List<Pending>();
        readonly List<JObject> recent = new List<JObject>();
        readonly Dictionary<string, JObject> blockBatches = new Dictionary<string, JObject>();
        readonly Dictionary<string, JArray> brokenHeld = new Dictionary<string, JArray>();
        readonly Queue<object[]> auditQueue = new Queue<object[]>();
        List<PlaceShape> shapes = new List<PlaceShape>();
        double shapesAt = -1e9, statsLogged;
        readonly List<Watch> inUse = new List<Watch>();     // windowless stores a player clicked lately
        int gen;
        bool recentDirty;
        string worldLogPath;
        System.Reflection.FieldInfo openedField;
        // counts for the measures (docs/storage-journal.md): every SlotModified, those that changed something, by actor
        long slotCalls, slotChanged, rewatched;
        readonly Dictionary<string, long> byActor = new Dictionary<string, long>();
        double statsSince;

        void JournalStart(ICoreServerAPI api)
        {
            Me = this;
            worldLogPath = Path.Combine(GamePaths.DataPath, "claudebots", "worldlog.jsonl");
            statsSince = statsLogged = Now();
            openedField = typeof(InventoryBase).GetField("openedByPlayerGUIds");
            api.Event.DidUseBlock += (p, sel) => Safe("use", () => PlayerUsed(p, sel?.Position));
            api.Event.BreakBlock += OnBreakBlock;
            api.Event.PlayerLeave += p => Safe("leave", () => PlayerGone(p));
            api.Event.PlayerDeath += (p, src) => Safe("death", () => PlayerGone(p));
            try
            {
                api.Logger.EntryAdded += OnLogEntry;
            }
            catch (Exception) { }
            api.Event.RegisterGameTickListener(TickWatch.Watched("store journal", dt => Safe("tick", JournalTick)), (int)(FlushEvery * 1000));
        }

        void Safe(string what, Action a)
        {
            try
            {
                a();
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] store journal, " + what + ": " + e.Message);
            }
        }

        static string KeyOf(BlockPos p) => p.X + "," + p.Y + "," + p.Z;

        static string CodeOf(ItemSlot sl) => sl == null || sl.Empty || sl.Itemstack.Collectible == null ? null : sl.Itemstack.Collectible.Code.ToShortString();

        // ---- the watches (made by the census) ----

        /// <summary>The inventory the journal watches at a block entity (the census's stores, and shelves and displays), or null.</summary>
        internal IInventory JournalInventory(BlockEntity be, out bool windowless)
        {
            windowless = false;
            if (be == null) return null;
            if (be is BlockEntityToolrack)
            {
                windowless = true;
                if (rackInvField == null)
                    rackInvField = typeof(BlockEntityToolrack).GetField("inventory", System.Reflection.BindingFlags.Instance
                        | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic);
                return rackInvField == null ? null : rackInvField.GetValue(be) as IInventory;
            }
            if (be is BlockEntityPitKiln || (be.Block?.Code?.Path ?? "").StartsWith("pitkiln")) return null;
            if (be is BlockEntityGroundStorage gs)
            {
                windowless = true;
                return gs.Inventory;
            }
            if (!(be is BlockEntityContainer bc)) return null;
            string n = be.GetType().Name;
            if (n.Contains("Shelf") || n.Contains("DisplayCase") || n.Contains("MoldRack"))
            {
                windowless = true;              // a shelf, a display case, a mold rack: taken by a click, no window
                return bc.Inventory;
            }
            if (be is BlockEntityGenericTypedContainer || be is BlockEntityCrate || n.Contains("Chest") || n.Contains("Basket")
                || n.Contains("StorageVessel") || n.Contains("Trunk") || n.Contains("Barrel"))
                return bc.Inventory;
            return null;
        }

        /// <summary>Watches a store (the census calls it for each it lists); a new inventory object there is watched anew.</summary>
        internal void WatchStore(BlockEntity be)
        {
            bool windowless;
            IInventory inv = JournalInventory(be, out windowless);
            if (inv == null) return;
            string key = KeyOf(be.Pos);
            Watch w;
            if (watches.TryGetValue(key, out w))
            {
                if (ReferenceEquals(w.Inv, inv) && !w.Broken)
                {
                    w.Gen = gen;
                    return;
                }
                Unwatch(w);                     // the chunk was unloaded and loaded again: a new inventory
                rewatched++;
            }
            w = new Watch
            {
                Key = key, Pos = be.Pos.Copy(), Inv = inv, IB = inv as InventoryBase, Windowless = windowless, Gen = gen,
                Block = be.Block?.Code?.ToShortString(), Kind = be.GetType().Name
            };
            Shadow(w);
            Watch ww = w;
            w.OnSlot = slot => SlotChanged(ww, slot);
            inv.SlotModified += w.OnSlot;
            if (w.IB != null)
            {
                w.OnClosed = pl => Safe("closed", () => Closed(ww, pl));
                w.IB.OnInventoryClosed += w.OnClosed;
            }
            watches[key] = w;
        }

        void Unwatch(Watch w)
        {
            try
            {
                if (w.OnSlot != null) w.Inv.SlotModified -= w.OnSlot;
                if (w.IB != null && w.OnClosed != null) w.IB.OnInventoryClosed -= w.OnClosed;
            }
            catch (Exception) { }
            watches.Remove(w.Key);
        }

        /// <summary>A new census begins: the watches it does not list again are let go at its end.</summary>
        void WatchBegin() => gen++;

        void WatchEnd()
        {
            var gone = new List<Watch>();
            foreach (Watch w in watches.Values) if (w.Gen != gen && !Active(w)) gone.Add(w);
            foreach (Watch w in gone) Unwatch(w);
        }

        /// <summary>A watch with a visit or a delta still waiting (kept till it is written).</summary>
        bool Active(Watch w)
        {
            foreach (Visit v in visits.Values) if (v.W == w) return true;
            foreach (Pending p in pending) if (p.W == w) return true;
            return false;
        }

        void Shadow(Watch w)
        {
            int n = w.Inv.Count;
            w.Codes = new string[n];
            w.Ns = new int[n];
            for (int i = 0; i < n; i++)
            {
                ItemSlot sl = w.Inv[i];
                w.Codes[i] = CodeOf(sl);
                w.Ns[i] = w.Codes[i] == null ? 0 : sl.StackSize;
            }
        }

        // ---- a slot changed ----

        void SlotChanged(Watch w, int slot)
        {
            try
            {
                slotCalls++;
                if (w.Broken || slot < 0) return;
                if (slot >= w.Codes.Length)
                {
                    Resync(w, null, null);
                    return;
                }
                ItemSlot sl = w.Inv[slot];
                string code = CodeOf(sl);
                int n = code == null ? 0 : sl.StackSize;
                string was = w.Codes[slot];
                int wasN = w.Ns[slot];
                if (code == was && n == wasN) return;               // marked dirty, nothing moved
                w.Codes[slot] = code;
                w.Ns[slot] = n;
                slotChanged++;
                // By itself: a slot turned into rot (spoilage, OnTransitionNow), or into another thing (drying, curing) —
                // no resident at it, no player in its window or at the pile (a player's swap in a slot is theirs).
                string by = BySelf(w, was, code);
                if (by != null)
                {
                    Delta(w, by, null, null, 0, was, -wasN);
                    Delta(w, by, null, null, 0, code, n);
                    return;
                }
                Attribute(w, was, code, wasN, n);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] store journal, slot: " + e.Message);
            }
        }

        /// <summary>A slot's delta to whoever made it.</summary>
        void Attribute(Watch w, string was, string code, int wasN, int n)
        {
            var parts = new List<KeyValuePair<string, int>>();
            if (was == code) parts.Add(new KeyValuePair<string, int>(code, n - wasN));
            else
            {
                if (was != null) parts.Add(new KeyValuePair<string, int>(was, -wasN));
                if (code != null) parts.Add(new KeyValuePair<string, int>(code, n));
            }
            ClaudeBotSystem b = Actor;
            if (b != null)
            {
                foreach (var kv in parts) Delta(w, "bot", b.JournalName, null, b.JournalId, kv.Key, kv.Value);
                return;
            }
            string uid = null, others = null;
            int openers = 0;
            foreach (string u in Openers(w))
            {
                if (openers == 0) uid = u;
                else others = others == null ? u : others + "," + u;
                openers++;
            }
            if (uid != null)
            {
                IPlayer pl = sapi.World.PlayerByUid(uid);
                string name = pl?.PlayerName ?? (uid == w.UsedUid ? w.UsedName : uid);
                foreach (var kv in parts)
                {
                    Visit v = Delta(w, "player", name, uid, 0, kv.Key, kv.Value);
                    if (others != null) (v.Others ?? (v.Others = new HashSet<string>())).Add(others);
                }
                return;
            }
            if (w.Windowless)
            {
                // A click on a pile, a shelf: the game calls DidUseBlock right after, in the same call — wait for it.
                foreach (var kv in parts) pending.Add(new Pending { W = w, Code = kv.Key, N = kv.Value, T = Now() });
                return;
            }
            // A perishable thing gone from its slot with nobody there (a dead earthworm, 21.11 «Проба» copy at +60 days): spoilt.
            string how = code == null && was != null && Perishes(was) && ByItself(w) ? "spoil" : "auto";
            foreach (var kv in parts) Delta(w, how, null, null, 0, kv.Key, kv.Value);
        }

        /// <summary>Whether a thing of this code changes by itself with time (rots, dries, expires).</summary>
        bool Perishes(string code)
        {
            var loc = new AssetLocation(code);
            CollectibleObject c = (CollectibleObject)sapi.World.GetItem(loc) ?? sapi.World.GetBlock(loc);
            return c?.TransitionableProps != null && c.TransitionableProps.Length > 0;
        }

        /// <summary>
        /// A slot that became another thing by itself, or null: «spoil» — a thing turned into rot (the game's own code
        /// game:rot) in a slot, whoever stands at the store but a resident in its tick (a window open does not make the
        /// rot a player's take); «transition» — another change of kind with nobody at the store (drying, curing).
        /// </summary>
        string BySelf(Watch w, string was, string code)
        {
            if (was == null || code == null || code == was || Actor != null) return null;
            if (code == "rot" && was != "rot") return "spoil";
            return ByItself(w) ? "transition" : null;
        }

        /// <summary>Nobody at the store now: no resident's tick, no window open, no player's click at the pile lately.</summary>
        bool ByItself(Watch w)
        {
            if (Actor != null || (w.Windowless && Now() - w.UsedAt < UseActive)) return false;
            foreach (string u in Openers(w)) return false;
            return true;
        }

        /// <summary>The players who hold the store's window open now.</summary>
        IEnumerable<string> Openers(Watch w)
        {
            if (w.IB == null || openedField == null) yield break;
            var set = openedField.GetValue(w.IB) as System.Collections.IEnumerable;
            if (set == null) yield break;
            var list = new List<string>();
            foreach (object o in set) if (o is string s) list.Add(s);
            foreach (string s in list) yield return s;
        }

        /// <summary>The whole inventory against its shadow (a change the game made without SlotModified): each difference as a delta.</summary>
        void Resync(Watch w, string byName, string byUid)
        {
            if (w.Broken) return;
            if (w.Codes.Length != w.Inv.Count)
            {
                var before = Totals(w);
                Shadow(w);
                var after = Totals(w);
                foreach (var kv in after) Diff(w, byName, byUid, kv.Key, kv.Value - (before.TryGetValue(kv.Key, out int b0) ? b0 : 0));
                foreach (var kv in before) if (!after.ContainsKey(kv.Key)) Diff(w, byName, byUid, kv.Key, -kv.Value);
                return;
            }
            for (int i = 0; i < w.Codes.Length; i++)
            {
                ItemSlot sl = w.Inv[i];
                string code = CodeOf(sl);
                int n = code == null ? 0 : sl.StackSize;
                if (code == w.Codes[i] && n == w.Ns[i]) continue;
                string was = w.Codes[i];
                int wasN = w.Ns[i];
                w.Codes[i] = code;
                w.Ns[i] = n;
                slotChanged++;
                if (byUid != null)
                {
                    if (was == code) Delta(w, "player", byName, byUid, 0, code, n - wasN);
                    else
                    {
                        if (was != null) Delta(w, "player", byName, byUid, 0, was, -wasN);
                        if (code != null) Delta(w, "player", byName, byUid, 0, code, n);
                    }
                }
                else if (BySelf(w, was, code) is string how)
                {
                    Delta(w, how, null, null, 0, was, -wasN);
                    Delta(w, how, null, null, 0, code, n);
                }
                else Attribute(w, was, code, wasN, n);
            }
        }

        void Diff(Watch w, string byName, string byUid, string code, int d)
        {
            if (d == 0) return;
            if (byUid != null) Delta(w, "player", byName, byUid, 0, code, d);
            else if (Actor != null) Delta(w, "bot", Actor.JournalName, null, Actor.JournalId, code, d);
            else Delta(w, "auto", null, null, 0, code, d);
        }

        Dictionary<string, int> Totals(Watch w)
        {
            var t = new Dictionary<string, int>();
            for (int i = 0; i < w.Codes.Length; i++)
                if (w.Codes[i] != null) t[w.Codes[i]] = (t.TryGetValue(w.Codes[i], out int n) ? n : 0) + w.Ns[i];
            return t;
        }

        /// <summary>One delta into its visit (made when needed); the store's census row to be looked at again now.</summary>
        Visit Delta(Watch w, string actor, string who, string uid, int botId, string code, int n)
        {
            string vk = actor + ":" + (uid ?? (botId > 0 ? "bot" + botId : "")) + "@" + w.Key;
            Visit v;
            if (!visits.TryGetValue(vk, out v))
            {
                visits[vk] = v = new Visit { Who = who, Uid = uid, Actor = actor, BotId = botId, W = w, First = Now() };
            }
            v.Last = Now();
            if (actor == "player") LookWitnesses(v, false);
            if (code != null && n != 0)
            {
                v.Net[code] = (v.Net.TryGetValue(code, out int had) ? had : 0) + n;
                touched.Add(w.Key);
                Recent(w, actor, who, code, n);
                byActor[actor] = (byActor.TryGetValue(actor, out long c) ? c : 0) + 1;
            }
            return v;
        }

        /// <summary>stores.json «recent»: what just changed, merged by store, actor and code within a minute.</summary>
        void Recent(Watch w, string actor, string who, string code, int n)
        {
            double now = Now();
            foreach (JObject r in recent)
                if ((string)r["key"] == w.Key && (string)r["actor"] == actor && (string)r["who"] == who && (string)r["code"] == code
                    && now - (double)r["t"] < 60)
                {
                    r["n"] = (int)r["n"] + n;
                    r["t"] = Math.Round(now, 1);
                    recentDirty = true;
                    return;
                }
            var o = new JObject
            {
                ["t"] = Math.Round(now, 1), ["key"] = w.Key, ["pos"] = new JArray(w.Pos.X, w.Pos.Y, w.Pos.Z), ["block"] = w.Block,
                ["actor"] = actor, ["who"] = who, ["code"] = code, ["n"] = n
            };
            recent.Add(o);
            while (recent.Count > RecentMax) recent.RemoveAt(0);
            recentDirty = true;
        }

        /// <summary>For Write: the recent changes still fresh (without the inner key).</summary>
        JArray RecentArray()
        {
            double now = Now();
            recent.RemoveAll(r => now - (double)r["t"] > RecentFor);
            var arr = new JArray();
            foreach (JObject r in recent)
            {
                var c = (JObject)r.DeepClone();
                c.Remove("key");
                arr.Add(c);
            }
            return arr;
        }

        JObject JournalStats()
        {
            double min = Math.Max(1.0 / 60, (Now() - statsSince) / 60);
            var by = new JObject();
            foreach (var kv in byActor) by[kv.Key] = kv.Value;
            return new JObject
            {
                ["watches"] = watches.Count, ["minutes"] = Math.Round(min, 1), ["slotCalls"] = slotCalls,
                ["slotChanged"] = slotChanged, ["perMinute"] = Math.Round(slotCalls / min, 2), ["rewatched"] = rewatched,
                ["deltas"] = by
            };
        }

        // ---- a player at a store ----

        /// <summary>DidUseBlock: a player opened a store with a window (a visit begins), or clicked one without (its change is theirs).</summary>
        internal void PlayerUsed(IServerPlayer p, BlockPos pos)
        {
            if (p != null) UsedBy(p.PlayerUID, p.PlayerName, pos);
        }

        /// <summary>A player (uid, name) used the block at pos (DidUseBlock; a test probe in a sandbox without a client).</summary>
        internal void UsedBy(string uid, string name, BlockPos pos)
        {
            if (uid == null || pos == null) return;
            Watch w;
            if (!watches.TryGetValue(KeyOf(pos), out w))
            {
                // Not watched yet (made since the last census, or its chunk just loaded): a store in a place is watched now.
                BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(pos);
                if (be == null || JournalInventory(be, out bool _) == null || PlaceAt(pos) == null) return;
                WatchStore(be);
                if (!watches.TryGetValue(KeyOf(pos), out w)) return;
                if (w.Windowless) return;       // its click already happened before this: unseen, the next one counts
            }
            if (w.Windowless)
            {
                // The deltas of this same call (SlotModified before DidUseBlock) are this player's; then the rest of the
                // pile against its shadow (the game changes a pile without SlotModified, GroundStorage.TryPutItem/TryTakeItem).
                for (int i = pending.Count - 1; i >= 0; i--)
                {
                    Pending d = pending[i];
                    if (d.W != w) continue;
                    Delta(w, "player", name, uid, 0, d.Code, d.N);
                    pending.RemoveAt(i);
                }
                w.UsedUid = uid;
                w.UsedName = name;
                w.UsedAt = Now();
                if (!inUse.Contains(w)) inUse.Add(w);
                Resync(w, name, uid);
                return;
            }
            Resync(w, null, null);              // (the shadow made right before the window's first move)
            Visit v = Delta(w, "player", name, uid, 0, null, 0);
            v.Opened = true;
        }

        void Closed(Watch w, IPlayer pl)
        {
            if (pl == null) return;
            string vk = "player:" + pl.PlayerUID + "@" + w.Key;
            if (visits.TryGetValue(vk, out Visit v)) v.Closed = true;
        }

        void PlayerGone(IServerPlayer p)
        {
            if (p == null) return;
            foreach (Visit v in visits.Values) if (v.Uid == p.PlayerUID) v.Closed = true;
        }

        /// <summary>BreakBlock (before the block goes): a watched store broken by a player — what it held, kept for DidBreakBlock.</summary>
        void OnBreakBlock(IServerPlayer p, BlockSelection sel, ref float dropMul, ref EnumHandling handling)
        {
            if (p != null && sel?.Position != null) Breaking(sel.Position);
        }

        /// <summary>A store about to be broken by a player: what it holds, kept for PlayerBlock; its falling out is no take.</summary>
        internal void Breaking(BlockPos pos)
        {
            try
            {
                string key = KeyOf(pos);
                Watch w;
                if (!watches.TryGetValue(key, out w)) return;
                Resync(w, null, null);
                var held = new JArray();
                foreach (var kv in Totals(w)) held.Add(new JObject { ["code"] = kv.Key, ["n"] = kv.Value });
                w.Broken = true;                // what falls out of it now is not a take
                brokenHeld[key] = held;
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] store journal, break: " + e.Message);
            }
        }

        /// <summary>
        /// A player broke or placed a block (BotManager's DidBreakBlock/DidPlaceBlock): written to the world log when it is in
        /// a place, a broken store with what it held. Returns the place (its residents are told) or null.
        /// </summary>
        internal PlaceHit PlayerBlock(string name, string uid, string what, Block block, BlockPos pos, out string held)
        {
            held = null;
            if (name == null || pos == null || block == null) return null;
            string key = KeyOf(pos);
            PlaceHit place = PlaceAt(pos);
            JArray items = null;
            if (what == "broke" && brokenHeld.TryGetValue(key, out items))
            {
                brokenHeld.Remove(key);
                if (watches.TryGetValue(key, out Watch w))
                {
                    WriteVisitsOf(w);
                    Unwatch(w);
                }
                touched.Add(key);
                if (items.Count > 0) held = ItemsText(items);
            }
            if (place == null) return null;
            if (items != null)
            {
                var ev = Line("broke_store", name, uid, "player", place, pos, block.Code?.ToShortString());
                ev["held"] = items;
                if (place.Players.Contains(name)) ev["member"] = true;
                Tell(ev);
                WorldLog(ev);
                return place;
            }
            if (block.Id == 0 || block.Replaceable >= 6000) return place;      // grass, snow: not news
            string bk = what + ":" + (uid ?? name) + "@" + place.Key;
            JObject batch;
            if (!blockBatches.TryGetValue(bk, out batch))
            {
                batch = Line(what, name, uid, "player", place, pos, null);
                batch["codes"] = new JObject();
                batch["at"] = new JArray();
                if (place.Players.Contains(name)) batch["member"] = true;
                blockBatches[bk] = batch;
            }
            string code = block.Code?.ToShortString() ?? "?";
            var codes = (JObject)batch["codes"];
            codes[code] = ((int?)codes[code] ?? 0) + 1;
            var at = (JArray)batch["at"];
            if (at.Count < 8) at.Add(new JArray(pos.X, pos.Y, pos.Z));
            batch["n"] = ((int?)batch["n"] ?? 0) + 1;
            return place;
        }

        static string ItemsText(JArray items)
        {
            var parts = new List<string>();
            foreach (JToken t in items) if (parts.Count < 8) parts.Add((int)t["n"] + " " + (string)t["code"]);
            return string.Join(", ", parts) + (items.Count > 8 ? ", …" : "");
        }

        // ---- the journal's tick: visits written, rows looked at again ----

        void JournalTick()
        {
            double now = Now();
            // Audit lines (another thread may write them): a new pile put down by a player is watched with all it holds.
            object[][] audits = null;
            lock (auditQueue)
            {
                if (auditQueue.Count > 0)
                {
                    audits = auditQueue.ToArray();
                    auditQueue.Clear();
                }
            }
            if (audits != null) foreach (object[] a in audits) NewPile(a);
            // Windowless deltas no DidUseBlock claimed: by itself or by a machine.
            for (int i = pending.Count - 1; i >= 0; i--)
            {
                Pending d = pending[i];
                if (now - d.T < PendingWait) continue;
                pending.RemoveAt(i);
                // No DidUseBlock claimed it: the player still busy at that pile (a held button) if one clicked lately,
                // else by itself or a machine.
                if (d.W.UsedUid != null && d.T - d.W.UsedAt < UseActive) Delta(d.W, "player", d.W.UsedName, d.W.UsedUid, 0, d.Code, d.N);
                else Delta(d.W, "auto", null, null, 0, d.Code, d.N);
            }
            // A pile a player is busy at (held right button, ctrl+click): its changes since are theirs.
            for (int i = inUse.Count - 1; i >= 0; i--)
            {
                Watch w = inUse[i];
                if (now - w.UsedAt >= UseActive || w.UsedUid == null || w.Broken)
                {
                    inUse.RemoveAt(i);
                    continue;
                }
                Resync(w, w.UsedName, w.UsedUid);
            }
            var done = new List<string>();
            foreach (KeyValuePair<string, Visit> kv in visits)
            {
                Visit v = kv.Value;
                double idle = now - v.Last;
                bool due;
                if (v.Actor == "player")
                {
                    bool open = false;
                    if (!v.W.Windowless) foreach (string u in Openers(v.W)) if (u == v.Uid) open = true;
                    if (open) LookWitnesses(v, false);       // the window open: who is looking now
                    if (v.W.Windowless) due = idle > PlayerQuiet;
                    else due = (v.Closed || !open) && idle > 0.5;
                    if (!due && now - v.First > VisitMax) due = true;
                    if (!due && sapi.World.PlayerByUid(v.Uid) == null && idle > PlayerQuiet) due = true;     // gone without closing
                }
                else if (v.Actor == "bot") due = idle > BotQuiet;
                else due = idle > AutoQuiet;
                if (due) done.Add(kv.Key);
            }
            foreach (string k in done)
            {
                Visit v = visits[k];
                visits.Remove(k);
                WriteVisit(v);
            }
            var flushed = new List<string>();
            foreach (KeyValuePair<string, JObject> kv in blockBatches)
                if (now - (double)kv.Value["t"] >= BlockBatch) flushed.Add(kv.Key);
            foreach (string k in flushed)
            {
                JObject b = blockBatches[k];
                blockBatches.Remove(k);
                WorldLog(b);
            }
            if (brokenHeld.Count > 32) brokenHeld.Clear();
            // The stores changed: their rows now, not in a minute (and the recent list).
            if (touched.Count > 0 || recentDirty)
            {
                bool any = touched.Count > 0;
                try
                {
                    LookTouched();              // writes stores.json when a row changed
                }
                catch (Exception e)
                {
                    touched.Clear();            // (not the same failure every second: the census looks at them anyway)
                    sapi.Logger.Warning("[ClaudeBot] store journal, rows: " + e.Message);
                }
                if (recentDirty && !any) Write();
                recentDirty = false;
            }
            if (now - statsLogged >= 600)
            {
                statsLogged = now;
                sapi.Logger.Notification("[ClaudeBot] store journal: {0}", JournalStats().ToString(Formatting.None));     // (braces: an argument, not the format)
            }
        }

        void WriteVisitsOf(Watch w)
        {
            var keys = new List<string>();
            foreach (KeyValuePair<string, Visit> kv in visits) if (kv.Value.W == w) keys.Add(kv.Key);
            foreach (string k in keys)
            {
                Visit v = visits[k];
                visits.Remove(k);
                WriteVisit(v);
            }
        }

        /// <summary>A wary village (Wary.cs): a player no member of it took from its store more than he put — a theft, for
        /// each resident of the village who saw him at it (named witnesses only: one who only glimpsed someone knows no name).</summary>
        void WaryTheft(Visit v, PlaceHit place, JArray took, JArray put)
        {
            if (place == null || place.VillageId <= 0 || v.Who == null || place.Players.Contains(v.Who) || v.Seen == null || v.Seen.Count == 0) return;
            int n = 0, back = 0;
            foreach (JToken t in took) n += (int?)t["n"] ?? 0;
            foreach (JToken t in put) back += (int?)t["n"] ?? 0;
            if (n <= 0 || back >= n) return;            // took and gave as much: a swap, no theft
            BotManager mgr = sapi.ModLoader.GetModSystem<BotManager>();
            if (mgr == null) return;
            bool first = true;
            foreach (ClaudeBotSystem b in mgr.Bots)
                if (v.Seen.Contains(b.JournalId) && place.Has(b.JournalId))
                {
                    try { b.WaryTheft(v.Who, n - back, first); } catch (Exception e) { sapi.Logger.Warning("[ClaudeBot] wary theft: " + e.Message); }
                    first = false;
                }
        }

        void WriteVisit(Visit v)
        {
            var took = new JArray();
            var put = new JArray();
            var codes = new List<string>(v.Net.Keys);
            codes.Sort(string.CompareOrdinal);
            foreach (string c in codes)
            {
                int n = v.Net[c];
                if (n < 0) took.Add(new JObject { ["code"] = c, ["n"] = -n });
                else if (n > 0) put.Add(new JObject { ["code"] = c, ["n"] = n });
            }
            if (took.Count == 0 && put.Count == 0 && !(v.Actor == "player" && v.Opened)) return;   // took and put back: nothing
            PlaceHit place = PlaceAt(v.W.Pos);
            var ev = Line("store", v.Who, v.Uid, v.Actor, place, v.W.Pos, v.W.Block);
            ev["took"] = took;
            ev["put"] = put;
            ev["store"] = StoreKind(v.W);
            if (v.BotId > 0) ev["bot"] = v.BotId;
            if (v.Actor == "bot") ev["own"] = true;                 // our resident's own deed: never a theft
            if (v.Opened) ev["open"] = true;
            if (v.Others != null) ev["others"] = new JArray(new List<string>(v.Others).ToArray());
            ev["from"] = Math.Round(v.First, 1);
            if (v.Actor == "player" && place != null && v.Who != null && place.Players.Contains(v.Who)) ev["member"] = true;
            if (v.Actor == "player")
            {
                LookWitnesses(v, true);
                Tell(ev, v.Seen ?? new HashSet<int>(), v.Glimpsed);
                if (WaryRules.On) WaryTheft(v, place, took, put);
            }
            WorldLog(ev);
            if (v.Actor == "bot" && v.BotId > 0)
            {
                // Its own deed at a store, by any way (a lid, storemove, dig store=true, a woodpile, a fill): it knows what
                // it left there — its look is the store as it is now, unless it closed a lid there after this began.
                BotManager mgr = sapi.ModLoader.GetModSystem<BotManager>();
                if (mgr != null) foreach (ClaudeBotSystem b in mgr.Bots) if (b.JournalId == v.BotId) b.StoreLookTouched(v.W.Pos, v.First);
            }
        }

        /// <summary>
        /// The visits at a store not written yet (their quiet time not over): what is known of them so far, in the world
        /// log's form — a resident opening the store now must not take them for a mystery (StoreLooks.cs, storelook.py).
        /// </summary>
        internal JArray PendingAt(BlockPos pos)
        {
            var list = new JArray();
            string key = KeyOf(pos);
            foreach (Visit v in visits.Values)
            {
                if (v.W.Key != key || v.Net.Count == 0) continue;
                var took = new JArray();
                var put = new JArray();
                foreach (var kv in v.Net)
                {
                    if (kv.Value < 0) took.Add(new JObject { ["code"] = kv.Key, ["n"] = -kv.Value });
                    else if (kv.Value > 0) put.Add(new JObject { ["code"] = kv.Key, ["n"] = kv.Value });
                }
                var r = new JObject { ["kind"] = "store", ["actor"] = v.Actor, ["pos"] = new JArray(pos.X, pos.Y, pos.Z),
                    ["from"] = Math.Round(v.First, 1), ["t"] = Math.Round(Now(), 1), ["took"] = took, ["put"] = put, ["pending"] = true };
                if (v.Who != null) r["who"] = v.Who;
                if (v.BotId > 0) r["bot"] = v.BotId;
                if (v.Actor == "player")
                {
                    PlaceHit place = PlaceAt(v.W.Pos);
                    if (place != null && v.Who != null && place.Players.Contains(v.Who)) r["member"] = true;
                    if (v.Seen != null && v.Seen.Count > 0) r["seen_by"] = new JArray(new List<int>(v.Seen).ToArray());
                    if (v.Glimpsed != null && v.Glimpsed.Count > 0) r["glimpsed_by"] = new JArray(new List<int>(v.Glimpsed).ToArray());
                }
                list.Add(r);
            }
            return list;
        }

        /// <summary>Who sees a player's visit now, gathered into it (at most every SeenEvery s, or now when forced).</summary>
        void LookWitnesses(Visit v, bool force)
        {
            if (v.Actor != "player" || (!force && Now() - v.SeenAt < SeenEvery)) return;
            v.SeenAt = Now();
            try
            {
                var ev = new JObject { ["pos"] = new JArray(v.W.Pos.X, v.W.Pos.Y, v.W.Pos.Z), ["uid"] = v.Uid };
                Look(ev, v.Seen ?? (v.Seen = new HashSet<int>()), v.Glimpsed ?? (v.Glimpsed = new HashSet<int>()));
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] store journal, witnesses: " + e.Message);
            }
        }

        static string StoreKind(Watch w)
        {
            string k = w.Kind ?? "";
            if (k.Contains("GroundStorage")) return "pile";
            if (k.Contains("Toolrack")) return "rack";
            if (k.Contains("Shelf")) return "shelf";
            if (k.Contains("Display")) return "display";
            if (k.Contains("MoldRack")) return "moldrack";
            if (k.Contains("Crate")) return "crate";
            string b = w.Block ?? k;
            int dash = b.IndexOf('-');
            return dash > 0 ? b.Substring(0, dash) : b;
        }

        JObject Line(string kind, string who, string uid, string actor, PlaceHit place, BlockPos pos, string block)
        {
            var ev = new JObject { ["t"] = Math.Round(Now(), 1), ["kind"] = kind, ["actor"] = actor };
            if (who != null) ev["who"] = who;
            if (uid != null) ev["uid"] = uid;
            ev["pos"] = new JArray(pos.X, pos.Y, pos.Z);
            if (block != null) ev["block"] = block;
            if (place != null)
            {
                ev["place"] = place.Key;
                ev["placeName"] = place.Name;
                if (place.VillageId > 0) ev["village"] = place.VillageId;
            }
            return ev;
        }

        /// <summary>
        /// The witnesses of a player's deed are told: those who saw the player (named) with his name, kept in the record's
        /// seen_by; those who saw only the store (glimpsed) that someone was at it, without the name. A visit passes what it
        /// gathered (looked at once more just before); a broken store is looked at now.
        /// </summary>
        void Tell(JObject ev, HashSet<int> named = null, HashSet<int> glimpsed = null)
        {
            if (named == null)
            {
                named = new HashSet<int>();
                glimpsed = new HashSet<int>();
                Look(ev, named, glimpsed);
            }
            named.Remove(0);
            var only = new HashSet<int>();
            if (glimpsed != null) only.UnionWith(glimpsed);
            only.ExceptWith(named);
            only.Remove(0);
            if (named.Count == 0 && only.Count == 0) return;
            if (named.Count > 0)
            {
                var sorted = new List<int>(named);
                sorted.Sort();
                ev["seen_by"] = new JArray(sorted.ToArray());
            }
            if (only.Count > 0)
            {
                var sorted = new List<int>(only);
                sorted.Sort();
                ev["glimpsed_by"] = new JArray(sorted.ToArray());      // saw someone at it, not who (no name)
            }
            // One of the village's own (a player member, its elder) at its stores is no news: no witness notice at all
            // (the record keeps who saw it, for «кто брал» of one who opens the store after).
            if ((bool?)ev["member"] == true) return;
            BotManager mgr = sapi.ModLoader.GetModSystem<BotManager>();
            if (mgr == null) return;
            foreach (ClaudeBotSystem b in mgr.Bots)
            {
                if (named.Contains(b.JournalId)) b.StoreSeen(ev, true);
                else if (only.Contains(b.JournalId)) b.StoreSeen(ev, false);
            }
        }

        void WorldLog(JObject ev)
        {
            try
            {
                var fi = new FileInfo(worldLogPath);
                if (fi.Exists && fi.Length > WorldLogMax) File.Move(worldLogPath, worldLogPath + ".old", true);
                File.AppendAllText(worldLogPath, ev.ToString(Formatting.None) + "\n");
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] cannot write worldlog.jsonl: " + e.Message);
            }
        }

        // ---- audit lines: a new pile on the ground ----

        void OnLogEntry(EnumLogType type, string message, params object[] args)
        {
            // Any thread, every log line: only a look and a queue here (no logging from inside).
            if (type != EnumLogType.Audit || message == null || args == null || args.Length < 4) return;
            if (!message.StartsWith("{0} Put {1}x{2} into new Ground storage", StringComparison.Ordinal)) return;
            lock (auditQueue)
            {
                if (auditQueue.Count < 64) auditQueue.Enqueue(args);
            }
        }

        void NewPile(object[] a)
        {
            var pos = a[3] as BlockPos;
            string name = a[0] as string;
            if (pos == null || name == null || watches.ContainsKey(KeyOf(pos)) || PlaceAt(pos) == null) return;
            string uid = null;
            foreach (IPlayer pl in sapi.World.AllOnlinePlayers) if (pl.PlayerName == name) uid = pl.PlayerUID;
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(pos);
            if (be == null || uid == null) return;
            WatchStore(be);
            if (!watches.TryGetValue(KeyOf(pos), out Watch w)) return;
            // Watched from empty: all it holds now is the player's put.
            for (int i = 0; i < w.Codes.Length; i++)
            {
                w.Codes[i] = null;
                w.Ns[i] = 0;
            }
            Resync(w, name, uid);
        }

        // ---- places: where a deed is the village's ----

        /// <summary>The place (a village, the base) a cell is in: the census's circles, the village's zones, its player members' claims.</summary>
        internal PlaceHit PlaceAt(BlockPos pos)
        {
            if (pos == null) return null;
            if (Now() - shapesAt > 60) RefreshShapes();
            foreach (PlaceShape s in shapes)
                foreach (int[] b in s.Boxes)
                    if (pos.X >= b[0] && pos.X <= b[3] && pos.Y >= b[1] && pos.Y <= b[4] && pos.Z >= b[2] && pos.Z <= b[5]) return s.Hit;
            return null;
        }

        void RefreshShapes()
        {
            shapesAt = Now();
            var list = new List<PlaceShape>();
            try
            {
                if (!File.Exists(boardPath))
                {
                    shapes = list;
                    return;
                }
                JObject board = JObject.Parse(File.ReadAllText(boardPath));
                var byKey = new Dictionary<string, PlaceShape>();
                foreach (JObject place in Places())
                {
                    string key = (string)place["key"];
                    var s = new PlaceShape { Hit = new PlaceHit { Key = key, Name = (string)place["name"] } };
                    if (key.StartsWith("village-") && int.TryParse(key.Substring(8), out int vid)) s.Hit.VillageId = vid;
                    var circles = place["circles"] as JArray ?? new JArray(place);
                    foreach (JToken t in circles)
                    {
                        int x = (int)t["x"], z = (int)t["z"], r = (int)t["r"];
                        int y1 = -1, y2 = 100000;
                        if (t["y"] != null)
                        {
                            int y = (int)t["y"];
                            y1 = y - ((int?)t["down"] ?? Vr);
                            y2 = y + ((int?)t["up"] ?? Vr);
                        }
                        else
                        {
                            int y = sapi.World.BlockAccessor.GetTerrainMapheightAt(new BlockPos(x, 0, z, 0));
                            if (y > 0)
                            {
                                y1 = y - 2 * Vr;
                                y2 = y + 2 * Vr;
                            }
                        }
                        s.Boxes.Add(new[] { x - r, y1, z - r, x + r, y2, z + r });
                    }
                    byKey[key] = s;
                    list.Add(s);
                }
                // Members: residents (bot ids) and players ("p:<Name>") of each place; no village — the base.
                if (board["members"] is JObject members)
                    foreach (var kv in members)
                    {
                        int? vid = (int?)kv.Value?["village"];
                        string key = vid.HasValue && byKey.ContainsKey("village-" + vid.Value) ? "village-" + vid.Value : "base";
                        if (!byKey.TryGetValue(key, out PlaceShape s)) continue;
                        if (kv.Key.StartsWith("p:")) s.Hit.Players.Add(kv.Key.Substring(2));
                        else if (int.TryParse(kv.Key, out int id)) s.Hit.Bots.Add(id);
                    }
                // The village's zones (claudebots/zones/registry.json: place = village id, boxes), 2 blocks round.
                string zp = Path.Combine(GamePaths.DataPath, "claudebots", "zones", "registry.json");
                if (File.Exists(zp) && JObject.Parse(File.ReadAllText(zp))["zones"] is JObject zones)
                    foreach (var kv in zones)
                    {
                        if (!(kv.Value is JObject z) || (string)z["status"] == "removed" || (string)z["status"] == "dropped") continue;
                        int? vid = (int?)z["place"];
                        if (!vid.HasValue || !byKey.TryGetValue("village-" + vid.Value, out PlaceShape s) || !(z["boxes"] is JArray boxes)) continue;
                        foreach (JToken b in boxes)
                            if (b is JArray a && a.Count == 6)
                                s.Boxes.Add(new[] { Math.Min((int)a[0], (int)a[3]) - 2, Math.Min((int)a[1], (int)a[4]) - 2, Math.Min((int)a[2], (int)a[5]) - 2,
                                                    Math.Max((int)a[0], (int)a[3]) + 2, Math.Max((int)a[1], (int)a[4]) + 2, Math.Max((int)a[2], (int)a[5]) + 2 });
                    }
                // The land claims of a village's player members are the village's too.
                foreach (JToken c in Claims())
                {
                    string owner = (string)c["owner"];
                    if (owner == null || !(c["areas"] is JArray areas)) continue;
                    foreach (PlaceShape s in list)
                        if (s.Hit.VillageId > 0 && s.Hit.Players.Contains(owner))
                            foreach (JToken a in areas)
                                if (a is JArray q && q.Count == 6)
                                    s.Boxes.Add(new[] { (int)q[0], (int)q[1], (int)q[2], (int)q[3], (int)q[4], (int)q[5] });
                }
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] store journal, places: " + e.Message);
            }
            shapes = list;
        }
    }

    public partial class ClaudeBotSystem
    {
        internal string JournalName => botName;
        internal int JournalId => Def?.Id ?? 0;

        /// <summary>A player's deed at a store that this resident saw (StoreCensus.Look): a notice; named — it saw the player.</summary>
        internal void StoreSeen(JObject ev, bool named = true)
        {
            try
            {
                if (bot == null || !bot.Alive) return;
                // Seen from outside: who rummaged in which store (or broke it) — never what was taken or put (the user's
                // scheme 21.11: a resident finds a shortage only when it opens the store itself, StoreLooks.cs).
                JObject e = NoticeEv((string)ev["kind"] == "broke_store" ? "broke_store" : "store");
                foreach (string k in new[] { "who", "pos", "block", "store", "placeName" })
                    if (ev[k] != null && (named || k != "who")) e[k == "who" ? "by" : k] = ev[k].DeepClone();
                if (!named) e["unseen"] = true;     // saw the store, not who was at it (no name)
                e["seen"] = true;
                e["witness"] = "store";
                Witnessed(e);                   // past the per-minute limit; a background memory, never a wake (brains.py)
            }
            catch (Exception ex)
            {
                SenseFail("notice store", ex);
            }
        }
    }

    public partial class BotManager
    {
        /// <summary>A player broke or placed a block: the journal writes it (in a place), every bot hears of it by its rules.</summary>
        internal void PlayerBlock(string name, string uid, string what, Block block, BlockPos pos)
        {
            if (name == null) return;
            StoreCensus.PlaceHit place = null;
            string held = null;
            try
            {
                place = StoreCensus.Me?.PlayerBlock(name, uid, what, block, pos, out held);
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] store journal, block: " + e.Message);
            }
            foreach (ClaudeBotSystem b in All()) b.PlayerChangedBlock(name, what, block, pos, place, held);
        }

        /// <summary>Each bot's tick with it as the store journal's actor (what changes in a store now is its own deed).</summary>
        void EachBot(Action<ClaudeBotSystem> tick)
        {
            foreach (ClaudeBotSystem b in All())
            {
                StoreCensus.Actor = b;
                long watched = TickWatch.Bot(b);        // who holds the main thread (TickWatch.cs)
                try
                {
                    tick(b);
                }
                finally
                {
                    StoreCensus.Actor = null;
                    TickWatch.Done(b, watched);
                }
            }
        }
    }
}
