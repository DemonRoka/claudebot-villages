using System;
using System.Collections.Generic;
using System.IO;
using System.Globalization;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        string recoveryJob;
        JArray recoveryAttempts;
        JObject failedLinks;

        void RecoveryNote(string action, string detail, string reason = null)
        {
            if (job == null) return;
            if (recoveryJob != job.Id) { recoveryJob = job.Id; recoveryAttempts = new JArray(); }
            if (recoveryAttempts.Count == 32) recoveryAttempts.RemoveAt(0);
            var note = new JObject { ["action"] = action, ["detail"] = Clip(detail, 180) };
            if (reason != null) note["reason"] = reason;
            recoveryAttempts.Add(note);
        }

        static string RecoveryAdvice(string reason)
        {
            switch (reason)
            {
                case "no_path": return "inspect the failed passage or record another route; do not repeat this order unchanged";
                case "not_loaded": return "wait for the area to load, then reassess from the current position";
                case "busy": return "wait for the occupied resource, then reassess the remaining work";
                case "no_item": return "check inventory and obtain the missing item/tool before resuming remaining work";
                case "hazard": return "leave the dangerous task suspended and choose a safe approach";
                case "blocked": return "check access, obstruction and free storage; resume only after the cause changes";
                default: return "inspect the result and remaining work before issuing another order";
            }
        }

        void AddRecovery(JObject ev, string id)
        {
            if (recoveryJob == id && recoveryAttempts != null && recoveryAttempts.Count > 0)
                ev["recovery"] = new JObject { ["attempts"] = recoveryAttempts.DeepClone() };
            if ((string)ev["state"] == "failed")
            {
                string advice = RecoveryAdvice((string)ev["reason"]);
                ev["nextAction"] = advice;
                // Brains that consume only msg must also see the actionable conclusion.
                var tried = new List<string>();
                if (recoveryJob == id && recoveryAttempts != null)
                    foreach (var a in recoveryAttempts)
                        if ((string)a["action"] == "exclude" || (string)a["action"] == "wait")
                            tried.Add((string)a["action"] + " " + Clip((string)a["detail"], 100));
                string summary = tried.Count == 0 ? "" : "; tried: " + Clip(string.Join("; ", tried), 260);
                ev["msg"] = (string)ev["msg"] + summary + "; next: " + advice;
            }
            if (recoveryJob == id) { recoveryJob = null; recoveryAttempts = null; }
        }

        // Only movement is retried. Work may already have consumed resources.
        IEnumerable<object> RecoverMovement(Func<IEnumerable<object>> make, string label)
        {
            for (int attempt = 0; attempt < 2; attempt++)
            {
                TaskFail failure = null;
                using (var it = make().GetEnumerator())
                {
                    while (true)
                    {
                        bool more;
                        try { more = it.MoveNext(); }
                        catch (TaskFail f) { failure = f; break; }
                        if (!more) break;
                        yield return it.Current;
                    }
                }
                if (failure == null) yield break;
                string reason = failure.Reason ?? FailReason(failure.Message);
                RecoveryNote("failed", label + ": " + failure.Message, reason);
                if (attempt == 0 && (reason == "busy" || reason == "not_loaded"))
                {
                    RecoveryNote("wait", "2 seconds before one movement retry", reason);
                    Progress("temporary movement failure; waiting once: " + reason);
                    yield return 2.0;
                }
                else throw new TaskFail(failure.Message, reason);
            }
        }

        string FailedLinksPath => Path.Combine(GamePaths.DataPath, "claudebots", def.Id.ToString(), "navigation-failures.json");

        static string LinkPoint(Vec3d p) => Math.Round(p.X, 1).ToString(CultureInfo.InvariantCulture) + ","
            + Math.Round(p.Y, 1).ToString(CultureInfo.InvariantCulture) + "," + Math.Round(p.Z, 1).ToString(CultureInfo.InvariantCulture);

        static string LinkKey(Vec3d a, Vec3d b) => LinkPoint(a) + ">" + LinkPoint(b);

        JObject FailedLinks()
        {
            if (failedLinks == null)
            {
                try { failedLinks = JObject.Parse(File.ReadAllText(FailedLinksPath)); }
                catch { failedLinks = new JObject(); }
            }
            var remove = new List<string>();
            foreach (var p in failedLinks.Properties())
            {
                double until;
                if (!(p.Value is JObject) || !double.TryParse((string)p.Value["until"], NumberStyles.Float,
                    CultureInfo.InvariantCulture, out until) || until <= Now() || until > Now() + 125)
                    remove.Add(p.Name);
            }
            foreach (string key in remove) failedLinks.Remove(key);
            return failedLinks;
        }

        void RememberLink(string key, string reason)
        {
            var links = FailedLinks();
            if (links.Count >= 128) { var first = links.Properties().GetEnumerator(); if (first.MoveNext()) links.Remove(first.Current.Name); }
            links[key] = new JObject { ["until"] = Now() + 120, ["reason"] = reason };
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(FailedLinksPath));
                File.WriteAllText(FailedLinksPath + ".tmp", links.ToString(Formatting.None));
                File.Move(FailedLinksPath + ".tmp", FailedLinksPath, true);
            }
            catch (Exception e) { sapi.Logger.Warning("[ClaudeBot] navigation memory: " + e.Message); }
        }
    }
}
