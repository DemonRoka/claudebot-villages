using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // A delivery can reserve a meeting without replacing the receiver's
        // current job. Separate keys let several neighbours release their own
        // meetings; expiration also covers a giver or controller disappearing.
        readonly Dictionary<string, double> receiveHolds = new Dictionary<string, double>();
        double receiveUntil;

        bool ReceivingNow => Seconds < receiveUntil;

        string ReceiveOrder(JObject o)
        {
            NeedBot();
            string key = (string)o["key"];
            if (string.IsNullOrWhiteSpace(key) || key.Length > 128) throw new TaskFail("receive needs a key of 1..128 characters");
            double sec = (double?)o["sec"] ?? 150;
            if (double.IsNaN(sec) || double.IsInfinity(sec)) throw new TaskFail("receive seconds must be finite");
            double now = Seconds;
            var expired = new List<string>();
            foreach (var pair in receiveHolds)
                if (pair.Value <= now) expired.Add(pair.Key);
            foreach (string old in expired) receiveHolds.Remove(old);
            if (sec <= 0) receiveHolds.Remove(key);
            else
            {
                if (!receiveHolds.ContainsKey(key) && receiveHolds.Count >= 8) throw new TaskFail("already waiting for eight deliveries");
                receiveHolds[key] = now + Math.Min(180, sec);
            }
            receiveUntil = 0;
            foreach (double until in receiveHolds.Values) receiveUntil = Math.Max(receiveUntil, until);
            if (ReceivingNow && job == null && queue.Count == 0) StopStroll();
            return "delivery holds " + receiveHolds.Count + "; idle held for " + Math.Ceiling(Math.Max(0, receiveUntil - now)) + " seconds; current work unchanged";
        }

        // ---- «постой, несу тебе»: a neighbour walking up to hand over a thing (Items.cs give) ----
        //
        // 24.11 «Тест-100» e8: «ты всё время отходишь, я не поспеваю», «Устинья keeps walking away (167 m)» — about one failed
        // hand-over in five: the giver chased a neighbour busy with a walk of their own for two minutes at the same pace. A
        // player calls «погоди!» and the friend stops; so a bot that sees a neighbour coming to it with a thing stands where it
        // is till they come up (or stop coming), then goes on with its own walk. Only while walking (WalkPlain) — work in place
        // goes on — and never swimming, fighting or hunting.

        /// <summary>The neighbour walking up to hand this bot something, till when (refreshed by each leg of their chase).</summary>
        ClaudeBotSystem handoverGiver;
        double handoverUntil;
        bool handoverSaid;

        /// <summary>The giver: «I am coming to you with it» (each chase leg: a few seconds more), or done (sec ≤ 0).</summary>
        internal void HandoverComing(ClaudeBotSystem giver, double sec)
        {
            if (sec <= 0)
            {
                if (handoverGiver == giver) { handoverGiver = null; handoverUntil = 0; handoverSaid = false; }
                return;
            }
            if (handoverGiver != giver) handoverSaid = false;
            handoverGiver = giver;
            handoverUntil = Seconds + sec;
        }

        /// <summary>How far off a giver makes the bot stand for them: near enough to see them coming.</summary>
        const double HandoverStandRange = 100;      // (40 till 26.11: «Тест-100» e1 — the recipients 70–90 m off walked on)

        /// <summary>A neighbour is coming up with a thing for it now: stand for them.</summary>
        bool HandoverDue()
        {
            ClaudeBotSystem g = handoverGiver;
            if (g == null) return false;
            if (Seconds >= handoverUntil || !g.InWorld || !InWorld || g.handoverTarget != this)
            {
                handoverGiver = null;
                handoverSaid = false;
                return false;
            }
            // (both bringing each other something: both walk on, they meet half way)
            if (handoverTarget == g || fight != null || (job != null && job.Verb == "hunt") || InDeepWater()) return false;
            double d = g.bot.ServerPos.DistanceTo(bot.ServerPos.XYZ);
            return d > 2.5 && d <= HandoverStandRange;
        }

        /// <summary>Stands, turned to the giver, while HandoverDue (a minute at most); said once.</summary>
        IEnumerable<object> StandForHandover()
        {
            double until = Seconds + 60;
            bot.wppathTraverser.Stop();
            while (Seconds < until && HandoverDue())
            {
                if (!handoverSaid)
                {
                    handoverSaid = true;
                    Progress("standing for " + handoverGiver.botName + ", who is bringing me something ("
                        + N(handoverGiver.bot.ServerPos.DistanceTo(bot.ServerPos.XYZ)) + " m off)");
                }
                FaceTowards(handoverGiver.bot.ServerPos.XYZ.AddCopy(0, 1.5, 0));
                yield return 0.5;
            }
        }

        /// <summary>The bot this one is walking to now to hand something over (Items.cs give), or null.</summary>
        internal ClaudeBotSystem handoverTarget;
    }
}
