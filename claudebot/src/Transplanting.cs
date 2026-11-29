using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        string TransplantPath => Path.Combine(Path.GetDirectoryName(InDir), "transplant.json");

        JObject ReadTransplant()
        {
            if (!File.Exists(TransplantPath)) return null;
            return JObject.Parse(File.ReadAllText(TransplantPath));
        }

        void WriteTransplant(JObject ticket, string stage)
        {
            ticket["stage"] = stage;
            File.WriteAllText(TransplantPath + ".tmp", ticket.ToString());
            File.Move(TransplantPath + ".tmp", TransplantPath, true);
        }

        bool PendingTransplant(JObject ticket) => ticket != null
            && (string)ticket["stage"] != "planted" && (string)ticket["stage"] != "cancelled";

        // One empty slot reserves room for the real drop, regardless of its growth stage or attributes.
        bool TransplantRoom()
        {
            for (int i = 0; i < bag.Count; i++) if (bag[i].Empty) return true;
            return false;
        }

        string TransplantSite(BlockPos to, Block sap, string forPlayer, int gap)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string blocked = WorkBlocked(to, forPlayer);
            if (blocked != null) return blocked;
            if (ba.GetBlockEntity(to) != null) return "something already lives or is stored at the new site";
            BlockPos fire = NearFire(to);
            if (fire != null) return "a fire is within 4 blocks of the new site (" + P(fire) + "): no tree by a fire";
            if (!GoodForSapling(to, sap, forPlayer)) return "the new site needs fertile soil, an empty dry cell and room above";
            if (!RoomForTree(to, gap, new List<BlockPos>())) return "another tree is too close to the new site";
            return null;
        }

        /// <summary>
        /// Move one named free sapling using normal breaking, dropped items and planting. A small per-bot ticket
        /// allows the same order to resume after interruption/restart; it never creates an item or substitutes a tree.
        /// </summary>
        IEnumerable<object> TransplantSkill(JObject o)
        {
            if ((bool?)o["cancel"] == true)
            {
                JObject cancelled = ReadTransplant();
                if (!PendingTransplant(cancelled))
                    job.Status = "no unfinished transplant to cancel";
                else
                {
                    WriteTransplant(cancelled, "cancelled");
                    job.Status = "cancelled transplant " + (string)cancelled["key"]
                        + "; existing plants and loose or carried items were left untouched";
                }
                yield break;
            }
            BlockPos from = PosOf(o["from"]), to = PosOf(o["to"]);
            string what = (string)o["what"];
            if (from == null || to == null || string.IsNullOrEmpty(what))
                throw new TaskFail("transplant from=[x,y,z] to=[x,y,z] what=sapling-pine-free");
            if (from.Equals(to) || Math.Abs(from.X - to.X) > 64 || Math.Abs(from.Y - to.Y) > 32 || Math.Abs(from.Z - to.Z) > 64)
                throw new TaskFail("choose a different planting site within 64 blocks");
            Block sap = Bare(sapi.World.GetBlock(new AssetLocation(what)));      // one under snow names the same sapling
            if (sap == null || !sap.Code.Path.StartsWith("sapling-") || !sap.Code.Path.EndsWith("-free"))
                throw new TaskFail("name one free sapling, such as sapling-pine-free");
            int gap = Math.Max(1, Math.Min(8, (int?)o["gap"] ?? 3));
            if (LoadArea(Math.Min(from.X, to.X) - gap, Math.Min(from.Z, to.Z) - gap,
                         Math.Max(from.X, to.X) + gap, Math.Max(from.Z, to.Z) + gap) > 0)
                throw new TaskFail("the planting area is loading; repeat this order in a few seconds");
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string forPlayer = ForPlayer(o);
            string key = P(from) + ">" + P(to) + ":" + sap.Code.ToShortString();
            JObject ticket = ReadTransplant();
            bool same = ticket != null && (string)ticket["key"] == key;
            Block original = ba.GetBlock(from);
            BlockPos oldFrom = ticket == null ? null : PosOf(ticket["from"]);
            BlockPos oldTo = ticket == null ? null : PosOf(ticket["to"]);
            bool redirect = !same && original.Id == 0 && (bool?)o["retarget"] == true
                && PendingTransplant(ticket) && oldFrom != null && oldFrom.Equals(from)
                && oldTo != null && (string)ticket["what"] == sap.Code.ToShortString();
            if (redirect)
            {
                // A stop after planting but before recording success must never move an unrelated spare item.
                if (LoadArea(oldTo.X, oldTo.Z, oldTo.X, oldTo.Z) > 0)
                    throw new TaskFail("the previous planting site is loading; repeat this order in a few seconds");
                if (SameUnderSnow(ba.GetBlock(oldTo), sap))
                    throw new TaskFail("the previous site already has that sapling; inspect it before asking for another move");
            }
            if (original.Id == 0 && same && SameUnderSnow(ba.GetBlock(to), sap))
            {
                WriteTransplant(ticket, "planted");
                job.Status = "sapling already transplanted from " + P(from) + " to " + P(to);
                yield break;
            }
            if (!SameUnderSnow(original, sap) && !(original.Id == 0 && (same || redirect)))
                throw new TaskFail("the original sapling is missing or changed; nothing uprooted");
            if (!same && !redirect && PendingTransplant(ticket))
            {
                if (oldFrom != null && oldTo != null && ba.GetBlock(oldFrom).Id == 0)
                    throw new TaskFail("finish the previous transplant first: " + (string)ticket["key"]);
            }
            string refusal = TransplantSite(to, sap, forPlayer, gap);
            if (refusal != null) throw new TaskFail(refusal + "; sapling kept");
            // Check the destination's physical approach before touching the original plant.
            foreach (object step in ReachFor(to)) yield return step;
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(Center(to)) > Reach || !InSight(to))
                throw new TaskFail("cannot reach the new planting site; sapling kept");
            if (redirect)
            {
                // Do not replace the saved destination until the new one passes physical checks.
                refusal = TransplantSite(to, sap, forPlayer, gap);
                if (refusal != null) throw new TaskFail(refusal + "; previous transplant destination kept");
                if (SameUnderSnow(ba.GetBlock(oldTo), sap))
                    throw new TaskFail("the previous site now has that sapling; previous transplant destination kept");
                ticket = (JObject)ticket.DeepClone();
                ticket["previousTo"] = ticket["to"].DeepClone();
                ticket["key"] = key;
                ticket["to"] = new JArray(to.X, to.Y, to.Z);
                WriteTransplant(ticket, (string)ticket["stage"]);
                Progress("changed planting site to " + P(to) + "; recovering the already lifted plant");
            }
            System.Func<ItemStack, bool> match = st => SaplingOf(st)?.Id == sap.Id;
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) Unequip();
            if (SameUnderSnow(original, sap))
            {
                System.Func<string> guard = () =>
                {
                    if (!SameUnderSnow(ba.GetBlock(from), sap)) return "the original sapling changed";
                    string why = WorkBlocked(from, forPlayer) ?? TransplantSite(to, sap, forPlayer, gap);
                    if (why != null) return why;
                    return TransplantRoom() ? null : "my bag is full; need one free slot before uprooting";
                };
                refusal = guard();
                if (refusal != null) throw new TaskFail(refusal + "; nothing uprooted");
                ticket = new JObject { ["key"] = key, ["from"] = new JArray(from.X, from.Y, from.Z),
                    ["to"] = new JArray(to.X, to.Y, to.Z), ["what"] = sap.Code.ToShortString() };
                WriteTransplant(ticket, "lifting");
                var outcome = new string[2];
                foreach (object step in DigBlock(from, outcome, guard)) yield return step;
                if (outcome[0] != null || outcome[1] != null) throw new TaskFail(outcome[0] ?? outcome[1]);
                if (ba.GetBlock(from).Id != 0) throw new TaskFail("the original sapling is still in place");
                Progress("lifted the sapling at " + P(from) + "; collecting its real drop");
            }
            // Also collect a drop left on the ground by an interrupted invocation.
            foreach (EntityItem item in GroundItems(Center(from), 3, match))
            {
                foreach (object step in PickUp(item)) yield return step;
            }
            if (BagFind(match) < 0) throw new TaskFail("sapling lifted but its planting item is not in my bag; resume after recovering it");
            WriteTransplant(ticket, "carrying");
            foreach (object step in ReachFor(to)) yield return step;
            refusal = TransplantSite(to, sap, forPlayer, gap);
            if (refusal != null) throw new TaskFail(refusal + "; planting item kept in my bag");
            if (EyeAt(bot.ServerPos.XYZ).DistanceTo(Center(to)) > Reach || !InSight(to))
                throw new TaskFail("cannot reach the new site; planting item kept in my bag");
            FaceTowards(Center(to));
            bot.ServerControls.Sneak = true;
            PlayAnim("interactstatic");
            try
            {
                yield return 0.5;
                refusal = TransplantSite(to, sap, forPlayer, gap);
                if (refusal != null) throw new TaskFail(refusal + "; planting item kept in my bag");
                refusal = PlantOne(to, match);
                if (refusal != null) throw new TaskFail(refusal);
            }
            finally
            {
                bot.ServerControls.Sneak = false;
                StopAnim("interactstatic");
            }
            WriteTransplant(ticket, "planted");
            job.Status = "transplanted " + sap.Code.ToShortString() + " from " + P(from) + " to " + P(to);
        }
    }
}
