using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// The cellar keeps food only, and only once it is dug and lined (15.11 «Проба», the admin's word; cellarkeep.py is the
    /// Python side). The stores of the village board (village.json: a store with cellar=true or a seal, its village's done
    /// «cellar» state) tell which vessels stand in a cellar: StoreTarget leaves them out of what it offers, and an explicit
    /// `store pos=` of something that is no food into one — or anything into a cellar not yet finished — is refused. (15.11
    /// 13:51 Гостомысл: «no store with room for drygrass … the only room is in the food vessel at 47837 109 61008 (store
    /// pos= puts it there all the same)» — Зарево's cellar vessel, the cellar still being lined.)
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static DateTime cellarBoardSeen = DateTime.MinValue;
        /// <summary>The board's cellar stores: x, y, z, 1 when the cellar is dug and lined (state «vessels» / «sealed»), else 0.</summary>
        static readonly List<int[]> cellarSpots = new List<int[]>();

        static void CellarBoard()
        {
            string path = Path.Combine(GamePaths.DataPath, "claudebots", "village.json");
            DateTime stamp;
            try { stamp = File.Exists(path) ? File.GetLastWriteTimeUtc(path) : DateTime.MinValue; }
            catch (Exception) { return; }
            if (stamp == cellarBoardSeen) return;
            cellarBoardSeen = stamp;
            cellarSpots.Clear();
            if (stamp == DateTime.MinValue) return;
            try
            {
                JObject board = JObject.Parse(File.ReadAllText(path));
                var places = new List<JObject>();
                foreach (JToken t in board["villages"] as JArray ?? new JArray())
                    if (t is JObject v) places.Add(v);
                places.Add(board);
                foreach (JObject v in places)
                {
                    string state = ((v["done"] as JObject)?["cellar"] as JObject)?["state"]?.ToString();
                    int finished = state == null || state == "vessels" || state == "sealed" ? 1 : 0;
                    foreach (JToken st in v["stores"] as JArray ?? new JArray())
                        try
                        {
                            if (!(st is JObject s) || !(s["pos"] is JArray p) || p.Count < 3) continue;
                            if (!((bool?)s["cellar"] ?? false) && s["seal"] == null) continue;
                            cellarSpots.Add(new[] { (int)p[0], (int)p[1], (int)p[2], finished });
                        }
                        catch (Exception) { }
                }
            }
            catch (Exception) { cellarSpots.Clear(); cellarBoardSeen = DateTime.MinValue; }      // (locked or half-written: no rules now, looked again next time)
        }

        // What a cellar's store may hold (stocks.CELLAR_FOOD in Python): grain, vegetables, fruit, meat and fish, meals, salted
        // things, dairy, eggs, seeds — not poison mushrooms. The game's own NutritionProps lacks flour, mushrooms, seeds, salt.
        static readonly string[] CellarFoodStarts = { "bread-", "pemmican-", "redmeat-", "bushmeat-", "poultry-", "fruit-", "vegetable-",
            "pickled", "cheese-", "honeycomb", "grain-", "flour-", "tuleroot", "cattailroot", "papyrusroot", "mushroom-", "egg", "porridge",
            "dough", "butter", "milk", "yoghurt", "seeds-", "crock-" };
        static readonly string[] CellarPoison = { "flyagaric", "earthball", "deathcap", "elfinsaddle", "jackolantern", "devilbolete",
            "bitterbolete", "devilstooth", "golddropmilkcap", "laughingjim", "foolsconecap", "sickener", "funeralbell", "pinkbonnet" };

        static bool CellarFood(Vintagestory.API.Common.ItemStack st)
        {
            string path = st?.Collectible?.Code?.Path ?? "";
            if (path.StartsWith("mushroom-"))
                foreach (string p in CellarPoison)
                    if (path.StartsWith("mushroom-" + p + "-") || path == "mushroom-" + p) return false;
            if (st?.Collectible?.NutritionProps != null) return true;
            foreach (string s in CellarFoodStarts)
                if (path.StartsWith(s, StringComparison.Ordinal)) return true;
            return path == "salt" || path == "pie" || path.StartsWith("pie-") || path.EndsWith("-cured") || path.EndsWith("-salted")
                || (path.StartsWith("fish") && !path.StartsWith("fishing"))
                || (path.StartsWith("claypot-") && path.EndsWith("-cooked")) || (path.StartsWith("bowl-") && path.EndsWith("-meal"));
        }

        /// <summary>-1: the place is no cellar's store; 0: a cellar not yet dug and lined (nothing goes in); 1: a finished cellar
        /// (food only). A store in the room: within 3 cells round a cellar store of the board and one up or down.</summary>
        int CellarState(BlockPos p)
        {
            CellarBoard();
            int best = -1;
            foreach (int[] c in cellarSpots)
                if (Math.Abs(c[0] - p.X) <= 3 && Math.Abs(c[1] - p.Y) <= 1 && Math.Abs(c[2] - p.Z) <= 3)
                    best = best == -1 ? c[3] : Math.Min(best, c[3]);
            return best;
        }
    }
}
