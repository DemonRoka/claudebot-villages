using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using System.Text;
using Vintagestory.API.Common;

namespace ClaudeBot
{
    /// <summary>
    /// Items as the admin panel shows and moves them, one class for players and bots (21.10: «у предметов ровно
    /// вся та же инфа, что и в игре», «перекладывать предметы в инвентаре НПС точно так же, как … игроков … общий
    /// обработчик и класс»): AdminLink uses it for the players' slots, ClaudeBot for the bots'. Since 0.3.0 (10.11) the
    /// panel bridge is part of this mod, so there is one file (operations/panel-items/test_shared_class.py checks it).
    /// </summary>
    public static class PanelItems
    {
        /// <summary>"-" for an empty slot, else the full code: what the panel saw in a slot when it asked for a move.</summary>
        public static string CodeOf(ItemSlot slot)
        {
            return slot == null || slot.Itemstack == null || slot.Itemstack.Collectible == null
                ? "-" : slot.Itemstack.Collectible.Code.ToString();
        }

        /// <summary>
        /// Moves the stack of one slot onto another the way the game does when a player clicks a slot while holding it:
        /// puts it there (merging with the same), otherwise swaps the two. Both calls check what each slot may hold and
        /// mark the slots dirty, which sends them to whoever sees them. expectFrom and expectTo are the codes the panel saw
        /// ("-" for empty; null: not checked): anything else there now and nothing is done, so a stale picture never moves
        /// the wrong thing. Answers "ok\tmoved\t&lt;moved&gt;\t&lt;of&gt;", "ok\tswapped" or "err\t&lt;why&gt;".
        /// </summary>
        public static string Move(IWorldAccessor world, ItemSlot from, ItemSlot to, string expectFrom, string expectTo)
        {
            if (from == null || to == null) return "err\tbad-slot";
            if (from == to) return "err\tsame";
            if (expectFrom != null && (CodeOf(from) != expectFrom || CodeOf(to) != (expectTo ?? "-"))) return "err\tchanged";
            if (from.Empty) return "err\tempty";
            int before = from.StackSize;
            int moved = from.TryPutInto(world, to, before);
            if (moved > 0) return "ok\tmoved\t" + moved + "\t" + before;
            if (!to.Empty && to.TryFlipWith(from)) return "ok\tswapped";
            return "err\tcannot";
        }

        class Tip
        {
            public int Size;
            public long At;
            public string Text;
        }

        static readonly ConditionalWeakTable<ItemStack, Tip> tips = new ConditionalWeakTable<ItemStack, Tip>();
        static readonly HashSet<string> failed = new HashSet<string>();

        /// <summary>
        /// The game's own tip of an item under its name, what a player reads hovering the slot (ItemSlot.GetStackDescription
        /// → CollectibleObject.GetHeldItemInfo): durability, tool tier and mining speed, how long it stays fresh or how far it
        /// has spoiled, nutrition, burning and smelting, quenching, a cutting's traits, a bag's contents, temperature… In the
        /// server's language and with the game's markup (VTML: font, strong, a…), which the panel turns into its own.
        /// Written for a copy in a slot of the same inventory, as the client writes it for its own copy: spoiling goes at
        /// that inventory's speed, and what the game updates on the way (the transition state, rot that is due) never
        /// touches the real item. Some items add lines only a client can make and throw on the server: what came before
        /// stays. A stack is asked again at most every 3 s (the bots write their state every second).
        /// </summary>
        public static string Info(ItemSlot slot, IWorldAccessor world)
        {
            ItemStack st = slot == null ? null : slot.Itemstack;
            if (st == null || st.Collectible == null) return null;
            long now = Environment.TickCount64;
            Tip tip;
            if (tips.TryGetValue(st, out tip) && tip.Size == st.StackSize && now - tip.At < 3000) return tip.Text;
            var dsc = new StringBuilder();
            try
            {
                st.Collectible.GetHeldItemInfo(new CopySlot(st.Clone(), slot.Inventory), dsc, world, false);
            }
            catch (Exception e)
            {
                if (failed.Add(st.Collectible.Code.ToString()))
                    world.Logger.Notification("[PanelItems] the game's tip of " + st.Collectible.Code + " stops on the server: " + e.Message);
            }
            tip = new Tip { Size = st.StackSize, At = now, Text = dsc.ToString().Trim() };
            tips.AddOrUpdate(st, tip);
            return tip.Text;
        }

        /// <summary>A copy of a stack in the inventory of the real one; the game's marks of a change go nowhere.</summary>
        class CopySlot : DummySlot
        {
            public CopySlot(ItemStack copy, InventoryBase inv) : base(copy, inv) { }

            public override void MarkDirty() { }
        }
    }
}
