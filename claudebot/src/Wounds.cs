using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The body hurt and by whom (docs/vs-thinktree-plan.md §4.1 К3, §4.2 node 3; 23.10 iron lab: Ратмир killed by a fallow
    /// buck on his hunt, nothing told anyone he was being struck). Events {"type": "hurt", by, byId, source, kind, dmg, hp,
    /// hpMax, pos, d, more} in events.jsonl: the game's own damage as it lands (EntityBehaviorHealth.onDamaged); one a source
    /// every 5 s, what came between summed into it (more: how many blows). Nothing runs from it here — the thinking tree
    /// (lifetree.py, node 3) decides: below 30 % the hunt, the mine, a far walk are left for the fire and rest. Monsters and
    /// storms are still no reason to flee (15.10); only the hunt keeps off strong game (Hunting.cs).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double HurtEvery = 5;
        Entity hurtWatched;
        readonly Dictionary<string, JObject> hurtPending = new Dictionary<string, JObject>();
        readonly Dictionary<string, double> hurtTold = new Dictionary<string, double>();
        readonly Dictionary<string, Entity> hurtBy = new Dictionary<string, Entity>();     // the striker of a pending hurt (Witness.cs)

        /// <summary>The body's health as a share of its most (1 when unknown).</summary>
        float HealthShare()
        {
            var h = bot?.WatchedAttributes.GetTreeAttribute("health");
            if (h == null) return 1f;
            float max = h.GetFloat("maxhealth");
            return max <= 0 ? 1f : h.GetFloat("currenthealth") / max;
        }

        /// <summary>Hooked once on each body the bot gets (OnEntitySpawned).</summary>
        void WatchHurt()
        {
            if (bot == null || hurtWatched == bot) return;
            var health = bot.GetBehavior<EntityBehaviorHealth>();
            if (health == null) return;
            hurtWatched = bot;
            EntityPlayerBot body = bot;
            health.onDamaged += (dmg, src) =>
            {
                try { if (bot == body && dmg > 0) Hurt(dmg, src); }
                catch (Exception e) { Log("hurt: " + e.Message); }
                return dmg;
            };
        }

        void Hurt(float dmg, DamageSource src)
        {
            Entity by = src?.GetCauseEntity() ?? src?.SourceEntity;
            string who = by is EntityPlayer ep && ep.Player != null ? ep.Player.PlayerName
                : by is EntityPlayerBot && by.GetName() != null ? by.GetName()
                : by != null ? by.Code?.Path ?? "?"
                : src == null ? "?" : src.Source.ToString().ToLowerInvariant();
            // A burn from a block is the fire it stands in (07.11 «Брод» №38: «by block» read as a poisoning by the agent)
            if (by == null && src != null && src.Type == EnumDamageType.Fire)
            {
                who = "fire";
                fireHurtAt = Seconds;   // the body steps out of it at once (FireStepTick)
            }
            if (by == null && src != null && src.Source == EnumDamageSource.Fall) FallDear();     // the way down there dear (Movement.cs)
            string key = by != null ? "e" + by.EntityId : who;
            NoteFoe(by, src);           // a creature struck: the body fights it back (Defense.cs)
            if (src != null && src.Type != EnumDamageType.Heal) NoteFightHurt(by, dmg);
            bool deliberate = by is EntityPlayer bp && NotePlayerBlow(bp, dmg);     // a player's blow: on purpose or by chance (PlayerDefense.cs)
            if (by is EntityPlayer sp) WaryShot(sp, src);       // a shot of his: a misdeed in a wary village (Wary.cs)
            JObject e;
            if (!hurtPending.TryGetValue(key, out e))
            {
                e = Ev("hurt");
                e["by"] = who;
                e["byId"] = by == null ? null : (JToken)by.EntityId;
                e["source"] = src == null ? null : src.Source.ToString();
                e["kind"] = src == null ? null : src.Type.ToString();
                e["dmg"] = 0.0;
                e["more"] = 0;
                hurtPending[key] = e;
            }
            if (by is EntityPlayer)
            {
                hurtBy[key] = by;
                e["player"] = true;
                if (deliberate) e["deliberate"] = true;     // (once on purpose, the event says so)
                else if (e["deliberate"] == null) e["deliberate"] = false;
            }
            e["dmg"] = Math.Round((double)e["dmg"] + dmg, 2);
            e["more"] = (int)e["more"] + 1;
            var h = bot.WatchedAttributes.GetTreeAttribute("health");
            float hp = h == null ? 0 : Math.Max(0, h.GetFloat("currenthealth") - dmg);      // after this blow lands
            e["hp"] = Math.Round(hp, 1);
            e["hpMax"] = h == null ? 0 : Math.Round(h.GetFloat("maxhealth"), 1);
            e["pos"] = new JArray(Math.Round(bot.ServerPos.X, 1), Math.Round(bot.ServerPos.Y, 1), Math.Round(bot.ServerPos.Z, 1));
            if (by != null) e["d"] = Math.Round(by.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1);
            double told;
            if (!hurtTold.TryGetValue(key, out told) || Seconds - told >= HurtEvery) FlushHurt(key);
        }

        double fireHurtAt = -1, fireStepAt = -1;

        /// <summary>
        /// Burnt by a fire it stands in or against: a step out of it at once, as a player steps off a fire, whatever the work
        /// (07.11 «Железный Брод» №38: Лада stood 4 min against the village's fire — KeepOffFires put her waypoint on the far
        /// side of the cell next to it, a clay mould lay in the next cell, the walk was caught there and each step back went
        /// into the fire again; the rest's own step away found the same way blocked). The step is to the nearest cell one
        /// can stand in whose body room keeps clear of every fire (FireAt), a cell or two off; the walk under way searches a
        /// new way from there. From the job tick, at most once in 2 s.
        /// </summary>
        void FireStepTick()
        {
            if (fireHurtAt < 0 || Seconds - fireHurtAt > 3 || Seconds - fireStepAt < 2) return;
            fireHurtAt = -1;
            fireStepAt = Seconds;
            Linger(CellOf(bot.ServerPos.XYZ), 0, 3);           // where it burnt: the next way goes round it (Linger.cs)
            BlockPos to = OutOfFire(bot.ServerPos.XYZ);
            if (to == null) return;
            Vec3d from = bot.ServerPos.XYZ.Clone();
            bot.wppathTraverser.Stop();
            double y = Free(to) ? to.Y : to.Y + Math.Max(0, LowFloorTop(to));
            FaceTowards(new Vec3d(to.X + 0.5, y, to.Z + 0.5));
            bot.TeleportToDouble(to.X + 0.5, y, to.Z + 0.5);      // a step off the fire, as a player steps off it
            Emit(Ev("bot", "msg", "stepped out of the fire at " + P(from) + " to " + P(to)));
        }

        /// <summary>
        /// The cells round a burning kiln's fire (or where the body just burnt) dear to the way's search, as a place it was
        /// caught at three times (Linger.cs: +24 m — a way round is taken, none barred). A pit kiln's fire burns what comes
        /// within 0.125 of its cell (BEBehaviorBurning fireCuboid), the middle of the next cell clears it by a hand's breadth:
        /// 07.11 «Брод» №40 Ратмир, the gap between the village's fire and a kiln — five burns, set on fire.
        /// </summary>
        void FireNeighboursDear(BlockPos fire)
        {
            if (fire == null) return;
            for (int dx = -1; dx <= 1; dx++)
                for (int dz = -1; dz <= 1; dz++)
                    for (int dy = -1; dy <= 0; dy++)
                        if (dx != 0 || dz != 0) Linger(new BlockPos(fire.X + dx, fire.Y + dy, fire.Z + dz, 0), 0, 3);
        }

        /// <summary>The cell to step to off the fires touching the body at p (null: no fire near, or nowhere to stand).</summary>
        BlockPos OutOfFire(Vec3d p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int px = (int)Math.Floor(p.X), py = (int)Math.Floor(p.Y + 0.01), pz = (int)Math.Floor(p.Z);
            var fires = new List<BlockPos>();
            for (int dx = -2; dx <= 2; dx++)
                for (int dz = -2; dz <= 2; dz++)
                    for (int dy = -1; dy <= 1; dy++)
                        if (FireAt(ba, px + dx, py + dy, pz + dz)) fires.Add(new BlockPos(px + dx, py + dy, pz + dz, 0));
            if (fires.Count == 0) return null;
            BlockPos best = null;
            double bestScore = double.MaxValue;
            for (int dx = -2; dx <= 2; dx++)
                for (int dz = -2; dz <= 2; dz++)
                {
                    if (dx == 0 && dz == 0) continue;
                    for (int dy = -1; dy <= 1; dy++)
                    {
                        var c = new BlockPos(px + dx, py + dy, pz + dz, 0);
                        if (!Standable(c) || ba.GetBlock(c, BlockLayersAccess.Fluid).Id != 0) continue;
                        // Two cells off: through a cell one can pass (no stepping through a wall).
                        if (Math.Max(Math.Abs(dx), Math.Abs(dz)) == 2)
                        {
                            var mid = new BlockPos(px + Math.Sign(dx), c.Y, pz + Math.Sign(dz), 0);
                            if (!Free(mid.UpCopy()) || (!Free(mid) && LowFloorTop(mid) < 0) || FireAt(ba, mid.X, mid.Y, mid.Z)) continue;
                        }
                        double clear = double.MaxValue;
                        foreach (BlockPos f in fires)
                        {
                            if (f.Y < c.Y - 1 || f.Y > c.Y + 1) continue;
                            // From the cell's middle to the fire cell's square, across: the body (0.3 wide each way) and
                            // a margin keep off it.
                            double ex = Math.Max(0, Math.Max(f.X - (c.X + 0.5), (c.X + 0.5) - (f.X + 1)));
                            double ez = Math.Max(0, Math.Max(f.Z - (c.Z + 0.5), (c.Z + 0.5) - (f.Z + 1)));
                            clear = Math.Min(clear, Math.Sqrt(ex * ex + ez * ez));
                        }
                        if (clear < 0.8) continue;
                        double score = HorizDist(p, new Vec3d(c.X + 0.5, c.Y, c.Z + 0.5)) + Math.Abs(dy) * 0.5;
                        if (score < bestScore)
                        {
                            bestScore = score;
                            best = c;
                        }
                    }
                }
            return best;
        }

        /// <summary>The hurts held back (blows within 5 s of the last told), once their 5 s are over: from the job tick.</summary>
        void HurtTick()
        {
            FireStepTick();
            if (hurtPending.Count == 0) return;
            foreach (string key in new List<string>(hurtPending.Keys))
            {
                double told;
                if (!hurtTold.TryGetValue(key, out told) || Seconds - told >= HurtEvery) FlushHurt(key);
            }
        }

        void FlushHurt(string key)
        {
            JObject e;
            if (!hurtPending.TryGetValue(key, out e)) return;
            hurtPending.Remove(key);
            hurtTold[key] = Seconds;
            int blows = (int)e["more"];
            if (blows <= 1) e.Remove("more");
            Emit(e);
            if ((bool?)e["player"] == true)
            {
                // A player struck it: the neighbours who saw it (or heard a fight) are told (Witness.cs).
                try
                {
                    var w = (JObject)e.DeepClone();
                    w["more"] = blows;
                    Entity striker;
                    hurtBy.TryGetValue(key, out striker);
                    hurtBy.Remove(key);
                    mgr?.WitnessHurt(this, w, striker);
                }
                catch (Exception ex) { Log("hurt witnesses: " + ex.Message); }
            }
        }

        /// <summary>
        /// `heal [what=]`: a poultice or a bandage laid on the bot's own wound as a player does — held, the right button
        /// kept down for the item's application time (CollectibleBehaviorHealingItem: 3 s for a poultice), then the game's
        /// own OnHeldInteractStop heals over its effect time and takes one (16.11 «Проба» e174: Гостомысл, wounded, had two
        /// poultices and no order to use them — `eat` refused them).
        /// </summary>
        static bool Heals(CollectibleObject c)
        {
            if (c is ICanHealCreature) return true;
            if (c?.CollectibleBehaviors != null)
                foreach (var b in c.CollectibleBehaviors) if (b is ICanHealCreature) return true;
            return false;
        }

        static float HealTime(CollectibleObject c)
        {
            if (c?.CollectibleBehaviors != null)
                foreach (var b in c.CollectibleBehaviors)
                    if (b is CollectibleBehaviorHealingItem hb) return Math.Max(hb.ApplicationTimeSec, 0.8f);
            return 1f;
        }

        IEnumerable<object> HealSkill(JObject o)
        {
            string what = (string)o["what"];
            System.Func<ItemStack, bool> named = what == null ? null : Matcher(what);
            System.Func<ItemStack, bool> heals = st => st != null && Heals(st.Collectible) && (named == null || named(st));
            ItemSlot slot = null;
            if (!bot.RightHandItemSlot.Empty && heals(bot.RightHandItemSlot.Itemstack)) slot = bot.RightHandItemSlot;
            else
            {
                int i = BagFind(heals);
                if (i >= 0) slot = bag[i];
            }
            if (slot == null)
                throw new TaskFail("nothing to heal with" + (what != null ? " like " + what : "") + " (a poultice or a bandage); " + CarriedText());
            var h = bot.WatchedAttributes.GetTreeAttribute("health");
            float before = h == null ? 0 : h.GetFloat("currenthealth"), max = h == null ? 0 : h.GetFloat("maxhealth");
            if (h != null && max > 0 && before >= max - 0.01f)
                throw new TaskFail("not hurt: health " + Math.Round(before, 1) + "/" + Math.Round(max, 1));
            string code = CodeOf(slot);
            CollectibleObject item = slot.Itemstack.Collectible;
            float hold = HealTime(item);
            double until = Seconds + hold;          // the button held as long as a player holds it
            while (Seconds < until) yield return null;
            if (slot.Empty || slot.Itemstack.Collectible != item) throw new TaskFail(code + " is gone from where it was");
            item.OnHeldInteractStop(hold, slot, bot, null, null);
            double settle = Seconds + 1;
            while (Seconds < settle) yield return null;
            h = bot.WatchedAttributes.GetTreeAttribute("health");
            float after = h == null ? 0 : h.GetFloat("currenthealth");
            job.Status = "laid " + code + " on my wound: health " + Math.Round(before, 1) + " → " + Math.Round(after, 1) + "/"
                + Math.Round(max, 1) + " (a poultice heals on for some seconds more); " + CarriedText();
        }
    }
}
