using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal sealed class Supply
    {
        public int Bag, Box;
    }
    internal sealed class StockReward
    {
        public Item Item { get; }
        public State Status { get; }
        public string Holding=>Status==State.Unknown?"未检测":Status==State.Held?"已持有":Status==State.Review?"待核对":"未持有";
        public string Caption=>(Status==State.Unknown?"":Status==State.Held?"✓  ":Status==State.Review?"?  ":"○  ")+Item.Name;
        public string Tone=>Status==State.Unknown?"#DED4C5":Status==State.Held?"#8BD6B2":Status==State.Review?"#D4B3FF":"#FFB080";
        public StockReward(Item item,State status)
        {
            Item=item;
            Status=status;
        }
    }
    internal sealed class Stock
    {
        public Offering Offer { get; }
        public Item Item { get; }
        public int? Bag { get; }
        public int? Box { get; }
        public StockReward First { get; }
        public StockReward[] Second { get; }
        public int OwnedRequired { get; }
        public int TotalRequired { get; }
        public int? Needed { get; }
        public string[] Missing { get; }
        public string Caption => Item.Name;
        Stock(Offering group,Character player,Catalog catalog,Dictionary<int,State> states)
        {
            Offer=group;
            Item=catalog.ById[group.Material];
            Supply amount;
            if (player!=null && !player.KeysUncertain && !player.UnclearItems.Contains(group.Material))
            {
                player.SupplyCounts.TryGetValue(group.Material,out amount);
                Bag=amount?.Bag??0;
                Box=amount?.Box??0;
            }
            string Name(int id)=>catalog.ById[id].Name;
            bool Held(int id)=>states[id]==State.Held;
            StockReward Reward(int id)=>new StockReward(catalog.ById[id],states[id]);
            First=Reward(group.First);
            Second=group.Last.Select(Reward).ToArray();
            var required=new[]{group.First}.Concat(group.Last).Where(id=>catalog.ById[id].Achievement).ToArray();
            TotalRequired=required.Length;
            OwnedRequired=required.Count(Held);
            var absent=required.Where(id=>states[id]==State.Missing || states[id]==State.Former).ToArray();
            Missing=absent.Select(Name).ToArray();
            // A held reward proves possession, never how many offerings were donated.
            if(player!=null && !required.Any(id=>states[id]==State.Review))
                Needed=absent.Select(id=>id==group.First?10:30).DefaultIfEmpty(0).Max();
        }

        public static IEnumerable<Stock> For(Character player,Catalog catalog)
        {
            var states=catalog.Compare(player).Concat(catalog.Compare(player,true)).ToDictionary(e=>e.Item.Id,e=>e.Status);
            return Offering.All.Select(group=>new Stock(group,player,catalog,states));
        }
    }
}
