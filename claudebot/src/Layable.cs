using System;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// What the game lets lie on the ground in a pile (15.11 «Проба» e129 follow-up: «не все вещи можно складывать на землю.
    /// Условно сухую траву положить так не получится»): a collectible with the ground-storable behaviour (CollectibleBehaviorGroundStorable,
    /// the same one `lay` in Placing.cs asks) can be laid as a block pile; anything else put down is an item entity that the game
    /// despawns after a while. Written once when the world runs, claudebots/layable.json:
    ///   {"ver": 1, "n": 123, "codes": {"stick": "Stacking:32", "ingot-copper": "Stacking:..", "bowl-blue-raw": "SingleCenter:1", ...}}
    /// the code without the domain, the layout and how many one cell holds. Python (layable.py) reads it; a code that is not
    /// there is not to be laid down. Only the answer of the running game counts: no hand-written lists.
    /// </summary>
    public partial class BotManager
    {
        static void AddLayable(JObject codes, CollectibleObject c)
        {
            if (c == null || c.Code == null) return;
            CollectibleBehaviorGroundStorable gs = c.GetBehavior<CollectibleBehaviorGroundStorable>();
            if (gs == null || gs.StorageProps == null) return;
            GroundStorageProperties p = gs.StorageProps;
            int cap = 1;
            switch (p.Layout)
            {
                case EnumGroundStorageLayout.Halves: cap = 2; break;
                case EnumGroundStorageLayout.WallHalves: cap = 2; break;
                case EnumGroundStorageLayout.Quadrants: cap = 4; break;
                case EnumGroundStorageLayout.Messy12: cap = 12; break;
                case EnumGroundStorageLayout.Stacking: cap = Math.Max(1, p.StackingCapacity); break;
            }
            codes[c.Code.Path] = p.Layout.ToString() + ":" + cap;
        }

        void WriteLayableList()
        {
            try
            {
                var codes = new JObject();
                // (World.Collectibles is a List<>: the game's compiler cannot see it, CS0012 — Items and Blocks, as AdminLink does)
                foreach (Item it in sapi.World.Items) AddLayable(codes, it);
                foreach (Block bl in sapi.World.Blocks) AddLayable(codes, bl);
                var all = new JObject { ["ver"] = 1, ["n"] = codes.Count, ["codes"] = codes };
                string path = Path.Combine(GamePaths.DataPath, "claudebots", "layable.json");
                File.WriteAllText(path + ".tmp", all.ToString(Newtonsoft.Json.Formatting.None));
                File.Move(path + ".tmp", path, true);
                sapi.Logger.Notification("[ClaudeBot] layable list written: " + codes.Count + " things the game lays on the ground");
            }
            catch (Exception e)
            {
                sapi.Logger.Warning("[ClaudeBot] layable list not written: " + e.Message);
            }
        }
    }
}
