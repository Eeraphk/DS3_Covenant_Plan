using System;
using System.Linq;
using System.Text;
using System.Threading;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void InventoryTests()
        {
            var catalog=new Catalog();
            var preview=Stock.For(null,catalog).ToList();
            Check(preview.Count==7 && preview.All(x=>x.Bag==null && x.Box==null && x.Needed==null && x.Missing.Length==0 &&
                x.Second.Concat(new[]{x.First}).All(r=>r.Status==State.Unknown && r.Caption==r.Item.Name)),
                "no character means unknown inventory and neutral reward labels");
            var c=new Character{Index=1,Name="测试余灰",Level=30,Journey=2};
            var group=Offering.All.Single(o=>o.Key=="sunlight");
            Stock Medal()=>Stock.For(c,catalog).Single(x=>x.Offer==group);
            var stock=Stock.For(c,catalog).ToArray();
            Check(stock.All(row=>row.First.Item.Id==row.Offer.First &&
                row.Second.Select(r=>r.Item.Id).SequenceEqual(row.Offer.Last)) &&
                stock.Single(s=>s.Offer.Key=="swordgrass").Second.Length==2,
                "each reward keeps its own catalog identity, including both rewards at thirty");
            Check(stock.Length==7 && stock.Count(x=>x.TotalRequired>0)==6 &&
                  stock.Single(x=>x.Offer.Key=="spear").TotalRequired==0,"DLC shown independently of farming");
            Check(stock.All(x=>x.Bag==0 && x.Box==0 && x.OwnedRequired==0) &&
                  stock.Where(x=>x.TotalRequired>0).Select(x=>x.Needed).OrderBy(x=>x)
                    .SequenceEqual(new int?[]{10,10,30,30,30,30}),"empty inventory and achievement presets");
            Reader.Note(c,group.Material,"背包",7);
            Reader.Note(c,group.Material,"背包",4);
            Reader.Note(c,group.Material,"仓库",44);
            Check(Medal().Bag==11 && Medal().Box==44 && Medal().OwnedRequired==0,
                "quantities add by location and cannot imply donations");
            c.Add(group.Last.Single(),"仓库");
            Check(Medal().Needed==10 && Medal().OwnedRequired==1,"held top reward, first tier missing");
            c.Add(group.First,"背包");
            Check(Medal().Needed==0 && Medal().Missing.Length==0,"all required rewards held");
            c.Owned.Remove(group.Last.Single());
            c.Past[group.Last.Single()]="固定地点拾取";
            Check(Medal().Needed==30 && Medal().OwnedRequired==1 && Medal().Second.Single().Holding=="未持有",
                "past evidence not counted as held");
            c.UnclearItems.Add(group.Last.Single());
            Check(Medal().Needed==null && Medal().Missing.Length==0 && Medal().Second.Single().Caption.Contains("?"),
                "uncertain reward has no inferred target");
            c.UnclearItems.Add(group.Material);
            Check(Medal().Bag==null && Medal().Box==null, "uncertain inventory never becomes zero");
            var other=new Character{Index=0,Name="第二人",Level=31,Journey=1};
            Reader.Note(other,group.Material,"仓库",1);
            Check(Stock.For(other,catalog).Single(x=>x.Offer==group).Box==1,"inventory isolation by character");
            var bytes=InventoryPreview.Encode(new[]{c,other},new DateTime(2026,12,12,12,30,0));
            var text=Encoding.UTF8.GetString(bytes);
            Check(text.Contains("\"needed\":null") && text.Contains("\"bag\":null") &&
                !text.Contains("spear") && !text.Contains("offered") && !text.Contains("path") &&
                !text.Contains("source") && !text.Contains("backup"), "only six rows and no files or inferred donations");
            var ten=Reader.Read(Fixture(true),CancellationToken.None);
            Check(InventoryPreview.Encode(ten,DateTime.Now).Length<32768,"all slots fit the local output pipe");
        }
    }
}
