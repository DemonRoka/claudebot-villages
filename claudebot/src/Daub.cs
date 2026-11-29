using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Wattle and daub (11.10, the carpenter's stone-age walls): a wattle of sticks (wattle-sticks-*, a fence) daubed as a
    /// player daubs it, raw daub in the right hand, right click: BlockWattleFence takes 6 (daubUpgradeAmount) and becomes
    /// daub-{the daub's colour}-wattle; BlockDaubWattle takes 1 of the same colour and goes on to -cracked, then -normal,
    /// a full block. The game's OnBlockInteractStart reads the player's hotbar, so the bot does the same steps itself.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>
        /// Order "daub": cells=[[x,y,z],...] or plan=name (its "daub" list): each wattle cell daubed to the end (8 raw daub
        /// a cell), a cell daubed already is gone on from its stage; the raw daub from the bag, the ground or the chests near.
        /// </summary>
        IEnumerable<object> DaubSkill(JObject o)
        {
            JArray arr = o["cells"] as JArray;
            if (o["plan"] != null)
            {
                JObject saved = LoadPlan((string)o["plan"]);
                arr = saved["daub"] as JArray;
                if (arr == null || arr.Count == 0) throw new TaskFail("the plan " + (string)o["plan"] + " has no daub");
            }
            if (arr == null || arr.Count == 0) throw new TaskFail("daub cells=[[x,y,z],...] or plan=name (wattle cells to daub)");
            string forPlayer = ForPlayer(o);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            System.Func<ItemStack, bool> isDaub = st => st != null && st.Collectible.Code.Path.StartsWith("daubraw");
            int full = 0, coats = 0;
            var skipped = new List<string>();
            string ranOut = null;
            foreach (JToken t in arr)
            {
                var c = t as JArray;
                if (c == null || c.Count < 3) continue;
                var p = new BlockPos((int)c[0], (int)c[1], (int)c[2], 0);
                string why = WorkBlocked(p, forPlayer);
                if (why != null) { skipped.Add(why); continue; }
                for (int stage = 0; stage < 3 && ranOut == null; stage++)
                {
                    Block b = ba.GetBlock(p);
                    string path = b.Code == null ? "" : b.Code.Path;
                    int need;
                    string color = null, next;
                    if (b is BlockWattleFence) { need = 6; next = null; }
                    else if (path.StartsWith("daub-") && path.EndsWith("-wattle")) { need = 1; color = b.Variant["color"]; next = "daub-" + color + "-cracked"; }
                    else if (path.StartsWith("daub-") && path.EndsWith("-cracked")) { need = 1; color = b.Variant["color"]; next = "daub-" + color + "-normal"; }
                    else
                    {
                        if (!path.StartsWith("daub-")) skipped.Add("no wattle at " + P(p) + " (" + path + ")");
                        break;
                    }
                    // The same colour as the coat on it (the game upgrades only with a matching daub).
                    string want = color;
                    System.Func<ItemStack, bool> fits = st => isDaub(st) && (want == null || st.Collectible.Variant["color"] == want);
                    if (CountCarried(fits) < need)
                    {
                        var got = new int[1];
                        foreach (object s in GatherSome(fits, need - CountCarried(fits), got)) yield return s;
                    }
                    var ok = new bool[1];
                    foreach (object s in InHand(fits, ok)) yield return s;
                    ItemSlot hand = bot.RightHandItemSlot;
                    if (!ok[0] || hand.Empty || !fits(hand.Itemstack) || hand.StackSize < need)
                    {
                        ranOut = "I ran out of daubraw" + (want != null ? "-" + want : "") + " (" + need + " for the coat at " + P(p) + "; " + CarriedText() + ")";
                        break;
                    }
                    IEnumerator<object> reach = ReachToUse(p).GetEnumerator();
                    string far = null;
                    while (true)
                    {
                        try
                        {
                            if (!reach.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            far = f.Message;
                            break;
                        }
                        yield return reach.Current;
                    }
                    if (far != null) { skipped.Add(far); break; }
                    if (next == null) next = "daub-" + hand.Itemstack.Collectible.Variant["color"] + "-wattle";
                    Block nb = sapi.World.GetBlock(new AssetLocation("game:" + next));
                    if (nb == null || nb.Id == 0) { skipped.Add("no block " + next); break; }
                    var mid = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
                    FaceTowards(mid);
                    PlayAnim("interactstatic");
                    yield return 0.35;
                    StopAnim("interactstatic");
                    if (ba.GetBlock(p).Id != b.Id) { skipped.Add(P(p) + " changed meanwhile"); break; }
                    hand.TakeOut(need);
                    hand.MarkDirty();
                    ba.SetBlock(nb.BlockId, p);
                    ba.TriggerNeighbourBlockUpdate(p);
                    sapi.World.PlaySoundAt(new AssetLocation("game:sounds/block/ceramicplace"), mid.X, mid.Y, mid.Z, null, true, 16, 1f);
                    coats++;
                    SyncGear();
                    SaveBag();
                    Progress("daubed " + P(p) + ": " + next);
                    yield return 0.2;
                }
                if (ba.GetBlock(p).Code.Path.EndsWith("-normal") && ba.GetBlock(p).Code.Path.StartsWith("daub-")) full++;
                if (ranOut != null) break;
            }
            job.Status = "daubed " + full + " of " + arr.Count + " cells to the end (" + coats + " coats)"
                + (ranOut != null ? "; stopped: " + ranOut : "") + (skipped.Count > 0 ? "; not done: " + string.Join("; ", skipped.GetRange(0, Math.Min(4, skipped.Count))) : "");
            if (coats == 0 && full < arr.Count) throw new TaskFail(job.Status);
        }
    }
}
