using System;

namespace ClaudeBot
{
    /// <summary>
    /// Which material of a family a thing is made of — the mirror of claudebot/materials.py (keep the lists alike; the test
    /// operations/material-priority/test_material_priority.py compares them). 15.11: bowls, pots, molds and
    /// crucibles were formed of FIRE clay while red and blue lay in the stores; fire clay is rare and the game takes it
    /// alone for refractory bricks and the clay oven. Red and blue first; fire clay kept for the oven, refractory and fire
    /// bricks and a tool head's clay covering. (No Regex: the game's compiler; plain prefixes.)
    /// </summary>
    static class Materials
    {
        /// <summary>The clay kinds in order of preference, by tier: red and blue alike, then fire.</summary>
        public static readonly string[] ClayOrder = { "clay-red", "clay-blue", "clay-fire" };
        static readonly int[] ClayTier = { 0, 0, 1 };

        /// <summary>The kept kinds (materials.py KEPT).</summary>
        public static readonly string[] Kept = { "clay-fire" };

        /// <summary>What fire clay is kept for: the start of the made thing's code or of a form's what= (FIRE_CLAY_FOR).</summary>
        public static readonly string[] FireClayFor = { "clayoven", "oven", "refractorybrick", "rawbrick-fire", "burnedbrick-fire",
                                                        "claybricks-good-fire", "claycovering" };

        /// <summary>Things the game makes of fire clay alone (ONLY).</summary>
        public static readonly string[] FireClayOnly = { "clayoven", "oven", "refractorybrick", "claycovering" };

        static string Thing(string thing)
        {
            if (thing == null) return "";
            string t = thing.ToLowerInvariant().TrimStart('=');
            int colon = t.IndexOf(':');
            return colon >= 0 ? t.Substring(colon + 1) : t;
        }

        static bool StartsWithAny(string s, string[] prefixes)
        {
            foreach (string p in prefixes) if (s.StartsWith(p, StringComparison.Ordinal)) return true;
            return false;
        }

        /// <summary>The thing is one of what fire clay is kept for.</summary>
        public static bool FireClayUse(string thing) => StartsWithAny(Thing(thing), FireClayFor);

        /// <summary>The game makes this thing of fire clay only (the clay oven).</summary>
        public static bool FireClayOnlyFor(string thing) => StartsWithAny(Thing(thing), FireClayOnly);

        /// <summary>A kept code (clay-fire).</summary>
        public static bool IsKept(string code) => Array.IndexOf(Kept, code) >= 0;

        /// <summary>May the code go into the thing without a last resort.</summary>
        public static bool Allowed(string code, string thing)
        {
            if (code == null) return true;
            if (FireClayOnlyFor(thing) && code.StartsWith("clay-", StringComparison.Ordinal)) return code == "clay-fire";
            return !IsKept(code) || (code == "clay-fire" && FireClayUse(thing));
        }

        /// <summary>
        /// The order a craft takes its ingredients in, low first: 0 for anything not of a family or allowed for the thing
        /// (the clay's tier among the allowed: red/blue 0), 10 for a kept kind the thing is not its use of — taken only
        /// when nothing else fits (the game's wildcard clay-* of mudbricks, roofing, daub, cobblestone).
        /// </summary>
        public static int Rank(string code, string thing)
        {
            int i = code == null ? -1 : Array.IndexOf(ClayOrder, code);
            if (i < 0) return 0;
            return Allowed(code, thing) ? (IsKept(code) ? 0 : ClayTier[i]) : 10;
        }
    }
}
