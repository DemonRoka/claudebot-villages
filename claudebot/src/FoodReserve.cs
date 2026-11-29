using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        // Explicit cargo quotas, per body. They protect food only; ordinary
        // take/store/give/trade remain deliberate actions with their own checks.
        readonly Dictionary<string, int> foodReserve = new Dictionary<string, int>();
        double foodReserveCheck;
        DateTime foodReserveStamp = DateTime.MinValue;
        string foodReserveError;

        static bool LiteralFoodCode(string code)
        {
            if (string.IsNullOrEmpty(code) || code.Length > 128 || code[0] == '-' || code[code.Length - 1] == '-') return false;
            foreach (char c in code)
                if (!(c >= 'a' && c <= 'z') && !(c >= '0' && c <= '9') && c != '-') return false;
            return true;
        }

        void ReadFoodReserve()
        {
            if (Seconds < foodReserveCheck) return;
            foodReserveCheck = Seconds + 3;
            string path = Path.Combine(GamePaths.DataPath, "claudebots", def.Id.ToString(), "food-reserve.json");
            try
            {
                if (!File.Exists(path))
                {
                    foodReserve.Clear();
                    foodReserveStamp = DateTime.MinValue;
                    foodReserveError = null;
                    return;
                }
                DateTime stamp = File.GetLastWriteTimeUtc(path);
                if (stamp == foodReserveStamp) return;
                if (new FileInfo(path).Length > 8192) throw new Exception("food reserve exceeds 8192 bytes");
                JObject doc = JObject.Parse(File.ReadAllText(path));
                if ((int?)doc["version"] != 1 || !(doc["keep"] is JObject)) throw new Exception("expected version=1, keep={code:quantity}");
                var next = new Dictionary<string, int>();
                foreach (JProperty p in ((JObject)doc["keep"]).Properties())
                {
                    string code = p.Name;
                    if (code.StartsWith("game:")) code = code.Substring(5);
                    if (next.Count >= 64 || !LiteralFoodCode(code)) throw new Exception("invalid literal food code");
                    if (p.Value.Type != JTokenType.Integer || (int)p.Value < 0 || (int)p.Value > 4096) throw new Exception("invalid food reserve quantity");
                    next[code] = (int)p.Value;
                }
                foodReserve.Clear();
                foreach (var kv in next) if (kv.Value > 0) foodReserve[kv.Key] = kv.Value;
                foodReserveStamp = stamp;
                foodReserveError = null;
            }
            catch (Exception e)
            {
                // An incomplete or broken edit cannot silently consume promised cargo.
                // Retain the last valid rules, publish the error, retry in three seconds.
                foodReserveError = e.Message;
            }
        }

        bool FoodIsReserved(ItemStack stack)
        {
            if (stack == null || stack.Collectible.Code == null) return false;
            ReadFoodReserve();
            string code = stack.Collectible.Code.ToShortString();
            int keep;
            foodReserve.TryGetValue(code, out keep);
            keep += OfferedFoodReserve(code);
            if (keep <= 0) return false;
            return CountCarried(s => s != null && s.Collectible.Code.ToShortString() == code) <= keep;
        }

        int OfferedFoodReserve(string code)
        {
            int count = 0;
            foreach (JObject offer in offers)
            {
                var give = offer["give"] as JObject;
                string what = (string)give?["what"];
                if (what == null || give["n"]?.Type != JTokenType.Integer) continue;
                if (what.StartsWith("=")) what = what.Substring(1);
                if (what.StartsWith("game:")) what = what.Substring(5);
                if (what == code && LiteralFoodCode(what)) count += Math.Max(0, Math.Min(4096, (int)give["n"]));
            }
            return count;
        }

        JObject FoodReserveJson()
        {
            ReadFoodReserve();
            var keep = new JObject();
            foreach (var kv in foodReserve) keep[kv.Key] = kv.Value;
            var result = new JObject { ["keep"] = keep };
            result["publishedOffersProtected"] = true;
            if (foodReserveError != null) result["error"] = foodReserveError;
            return result;
        }
    }
}
