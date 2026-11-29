using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// What a resident last saw inside each store it opened (21.11, the user's scheme after «Проба»: a resident watching a
    /// player at a chest sees only that he rummaged there, not what he took — docs/witnesses.md «Склад»). Its own memory,
    /// claudebots/N/store-looks.json {"x,y,z": {t, pos, block, items {code: n}, free, slots, food, open, lived}}, at most
    /// LooksMax stores: a closed one is kept before one that stands open to the eye (open: a pile, a rack, a shelf), then
    /// the newer. This is all a resident knows of what closed stores hold (storeknow.py makes its words of it; the body's
    /// planners keep the census). lived: copied once from the census for who already lived in the village when this rule
    /// came (Census.cs LivedOnce).
    /// When its body opens a store (Items.cs Lid: take, put, compact, the dairy), the contents as they are then are
    /// compared with its last look there: a difference is its own event {"type": "notice", "what": "store_look", pos,
    /// block, since (its last look), was {code: n}, now {code: n}} — the Python side (storelook.py) explains it from the
    /// world log (a neighbour's take, rot, a player it saw rummaging) and says it in words. Never a look before: only
    /// remembered. On closing the lid the contents after its own deed become its last look.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int LooksMax = 200;       // village-1 of «Проба» has 72 closed stores by itself
        const int LookInMax = 12;       // stores one order looks into
        JObject storeLooks;
        BlockPos lookOpen;          // a lid it opened and has not closed yet
        string LooksPath => Path.Combine(GamePaths.DataPath, "claudebots", def.Id.ToString(), "store-looks.json");

        static Dictionary<string, int> StoreTotals(IInventory inv)
        {
            var t = new Dictionary<string, int>();
            if (inv == null) return t;
            for (int i = 0; i < inv.Count; i++)
            {
                ItemSlot sl = inv[i];
                if (sl == null || sl.Empty || sl.Itemstack.Collectible == null) continue;
                string c = sl.Itemstack.Collectible.Code.ToShortString();
                t[c] = (t.TryGetValue(c, out int n) ? n : 0) + sl.StackSize;
            }
            return t;
        }

        static JObject ItemsJson(Dictionary<string, int> t)
        {
            var keys = new List<string>(t.Keys);
            keys.Sort(string.CompareOrdinal);
            var o = new JObject();
            foreach (string k in keys) o[k] = t[k];
            return o;
        }

        JObject Looks()
        {
            if (storeLooks != null) return storeLooks;
            try
            {
                storeLooks = File.Exists(LooksPath) ? JObject.Parse(File.ReadAllText(LooksPath)) : new JObject();
            }
            catch (Exception)
            {
                storeLooks = new JObject();
            }
            return storeLooks;
        }

        void SaveLooks()
        {
            try
            {
                JObject looks = Looks();
                if (looks.Count > LooksMax)
                {
                    var all = new List<KeyValuePair<double, string>>();
                    foreach (var kv in looks)
                    {
                        double t = (double?)kv.Value?["t"] ?? 0;
                        if ((bool?)kv.Value?["open"] == true) t -= 1e12;        // what stands open to the eye goes first
                        all.Add(new KeyValuePair<double, string>(t, kv.Key));
                    }
                    all.Sort((a, b) => a.Key.CompareTo(b.Key));
                    for (int i = 0; i < all.Count - LooksMax; i++) looks.Remove(all[i].Value);
                }
                Directory.CreateDirectory(Path.GetDirectoryName(LooksPath));
                File.WriteAllText(LooksPath + ".tmp", looks.ToString(Formatting.None));
                // The service reads it every turn and Windows refuses the replace meanwhile (as with stores.json).
                for (int i = 0; ; i++)
                {
                    try
                    {
                        File.Move(LooksPath + ".tmp", LooksPath, true);
                        return;
                    }
                    catch (Exception) when (i < 4)
                    {
                        System.Threading.Thread.Sleep(5 * (i + 1));
                    }
                }
            }
            catch (Exception e)
            {
                Log("store looks: " + e.Message);
            }
        }

        /// <summary>The lid opened (Items.cs Lid): what is inside now against its last look there — a difference is its own event.</summary>
        void StoreLookOpen(BlockPos pos)
        {
            try
            {
                BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(pos);
                IInventory inv = InventoryAt(be);
                if (inv == null) return;
                Dictionary<string, int> now = StoreTotals(inv);
                string key = pos.X + "," + pos.Y + "," + pos.Z;
                lookOpen = pos.Copy();
                JObject last = Looks()[key] as JObject;
                if (last == null || !(last["items"] is JObject was)) return;            // never looked in: nothing to compare
                bool same = was.Count == now.Count;
                if (same)
                    foreach (var kv in now)
                        if ((int?)was[kv.Key] != kv.Value) { same = false; break; }
                if (same) return;
                JObject e = NoticeEv("store_look");
                e["pos"] = new JArray(pos.X, pos.Y, pos.Z);
                e["block"] = be.Block?.Code?.ToShortString();
                e["since"] = last["t"];
                e["was"] = was.DeepClone();
                e["now"] = ItemsJson(now);
                // Deeds at it not in the world log yet (their quiet time not over): known for the explanation.
                JArray pending = StoreCensus.Me?.PendingAt(pos);
                if (pending != null && pending.Count > 0) e["pending"] = pending;
                Emit(e);
            }
            catch (Exception ex)
            {
                Log("store look: " + ex.Message);
            }
        }

        /// <summary>A lid it opened and a job dropped half way (Jobs.cs PauseCurrent/FinishJob): closed as the store is now.</summary>
        void CloseLeftLook()
        {
            if (lookOpen != null) StoreLookClose(lookOpen);
        }

        /// <summary>
        /// Its own deed at a store was written to the world log (StoreJournal.cs WriteVisit), by whatever way the body did
        /// it: what it left there is its look now — unless it closed a lid there after the deed began (that look is newer).
        /// </summary>
        internal void StoreLookTouched(BlockPos pos, double since)
        {
            JObject last = Looks()[pos.X + "," + pos.Y + "," + pos.Z] as JObject;
            if (last != null && ((double?)last["t"] ?? 0) >= since) return;
            StoreLookClose(pos);
        }

        /// <summary>The lid closed: the contents after its own deed are its last look at this store.</summary>
        void StoreLookClose(BlockPos pos)
        {
            lookOpen = null;
            try
            {
                BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(pos);
                IInventory inv = InventoryAt(be);
                if (inv == null) return;
                var row = new JObject
                {
                    ["t"] = Math.Round(Now(), 1),
                    ["pos"] = new JArray(pos.X, pos.Y, pos.Z),
                    ["block"] = be.Block?.Code?.ToShortString(),
                    ["items"] = ItemsJson(StoreTotals(inv)),
                };
                int free = 0;
                for (int i = 0; i < inv.Count; i++) if (inv[i] == null || inv[i].Empty) free++;
                row["free"] = free;
                row["slots"] = inv.Count;
                if (StandsOpen(be)) row["open"] = true;
                JToken food = StoreCensus.Me?.RowOf(be)?["food"];      // how fresh it was, how many servings (foodbudget.py)
                if (food != null) row["food"] = food.DeepClone();
                Looks()[pos.X + "," + pos.Y + "," + pos.Z] = row;
                SaveLooks();
            }
            catch (Exception ex)
            {
                Log("store look: " + ex.Message);
            }
        }

        /// <summary>A store with a lid on it (22.11, storeknow.py): what is inside is seen by opening it and no other way —
        /// not by inspect, not by the eyes from beside it, not by the block's own info (a crate's label).</summary>
        static bool ShutAway(BlockEntity be)
        {
            if (be == null || StandsOpen(be)) return false;
            return be is BlockEntityBarrel || IsStore(be) || (be.Block?.Code?.Path ?? "").StartsWith("crock");
        }

        /// <summary>A store whose things are in plain sight: no look is needed to know them.</summary>
        static bool StandsOpen(BlockEntity be)
        {
            if (be is BlockEntityToolrack || be is BlockEntityGroundStorage) return true;
            string n = be.GetType().Name;
            return n.Contains("MoldRack") || n.Contains("Shelf") || n.Contains("Display");
        }

        /// <summary>
        /// Once, for a resident who lived in the village before looks were all it knew (Census.cs LivedOnce): the closed
        /// stores as the census had them, remembered (lived, the census's time). A look of its own stays; no event.
        /// </summary>
        internal int RememberLived(List<JObject> rows)
        {
            JObject looks = Looks();
            int added = 0;
            foreach (JObject row in rows)
            {
                var p = (JArray)row["pos"];
                string key = (int)p[0] + "," + (int)p[1] + "," + (int)p[2];
                if (looks[key] != null) continue;
                looks[key] = row.DeepClone();
                added++;
            }
            if (added > 0) SaveLooks();
            return added;
        }

        /// <summary>
        /// {"do": "lookin", "cells": [[x,y,z], …], "what"}: goes to each store and looks inside as a player does — up to
        /// it, the lid, what is there, the lid shut (its look renewed; a difference is its store_look as ever). At most
        /// LookInMax of them; with what, it stops at the first that holds it. Stopped half way, what it saw stays known.
        /// </summary>
        IEnumerable<object> LookInSkill(JObject o)
        {
            var cells = o["cells"] as JArray;
            if (cells == null || cells.Count == 0) throw new TaskFail("look into which stores? cells=[[x,y,z],...]");
            string what = (string)o["what"];
            System.Func<ItemStack, bool> wanted = what == null ? null : Matcher(what);
            var saw = new List<string>();
            var missed = new List<string>();
            string found = null;
            for (int c = 0; c < cells.Count && c < LookInMax && found == null; c++)
            {
                var at = cells[c] as JArray;
                if (at == null || at.Count < 3) continue;
                var pos = new BlockPos((int)at[0], (int)at[1], (int)at[2], 0);
                IEnumerator<object> walk = ReachToUse(pos).GetEnumerator();
                string fail = null;
                try
                {
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            fail = f.Message;
                            break;
                        }
                        yield return walk.Current;
                    }
                }
                finally
                {
                    walk.Dispose();
                }
                BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(pos);
                IInventory inv = InventoryAt(be);
                if (fail == null && inv == null) fail = "no store there";
                if (fail == null && Locked(pos)) fail = "locked";
                if (fail != null)
                {
                    missed.Add(P(pos) + " (" + fail + ")");
                    continue;
                }
                FaceTowards(new Vec3d(pos.X + 0.5, pos.Y + 0.5, pos.Z + 0.5));
                Lid(pos, true);
                try
                {
                    yield return 0.6;
                    int free = 0;
                    for (int i = 0; i < inv.Count; i++)
                    {
                        if (inv[i] == null || inv[i].Empty) free++;
                        else if (wanted != null && found == null && wanted(inv[i].Itemstack)) found = P(pos);
                    }
                    var parts = new List<string>();
                    foreach (var kv in StoreTotals(inv)) parts.Add(kv.Key + " x" + kv.Value);
                    saw.Add(P(pos) + " [free " + free + " of " + inv.Count + "]: " + (parts.Count > 0 ? string.Join(", ", parts) : "empty"));
                }
                finally
                {
                    Lid(pos, false);
                }
                yield return 0.2;
            }
            if (saw.Count == 0) throw new TaskFail("looked into no store; not reached: " + string.Join("; ", missed));
            job.Status = "looked into " + saw.Count + " stores: " + string.Join("; ", saw)
                + (what == null ? "" : found != null ? "; found " + what + " at " + found : "; no " + what + " in these")
                + (missed.Count > 0 ? "; not reached: " + string.Join("; ", missed) : "");
        }
    }
}
