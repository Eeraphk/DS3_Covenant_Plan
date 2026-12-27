using System;
using System.Linq;
using System.Collections.Generic;
using System.IO;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void JourneyTests(string root)
        {
            var db=new Catalog();
            var book=new Itinerary(db);
            RoutePatterns(book);
            ProgressTests(book);
            QuestTests(book);
            NestTests(book);
            int Id(string name)=>db.Items.Single(x=>x.Name==name).Id;
            var guest=new Character{Index=0,Name="旅人",Journey=1,Level=2,HistoryReadable=true};
            var state=new HeroPlan{Lap=1};
            var account=new Journal();
            Planner Plan()=>new Planner(book,account,state,guest,db.Compare(guest));
            var p=Plan();
            Check(book.Trophies.Count==43&&book.Drops.Count==934&&p.Total==244&&p.Remaining==244,
                "43 trophies, 934 routes and 244 unique achievement entries");
            Check(p.Steps.Count(r=>r.Item!=null)==244&&p.Steps.All(r=>r.Lap<=3)&&p.Steps.First().Key=="ash",
                "fresh journey starts at cemetery and closes in three runs");
            Check(p.Steps.Where(r=>r.Group=="结局").Select(r=>r.Key).SequenceEqual(Itinerary.Finals),
                "complex ending, fire keeper, then link");
            Check(p.Steps.Count(r=>r.Item?.Kind=="戒指"&&r.Item.Cycle==2)==21 &&
                p.Steps.Count(r=>r.Item?.Kind=="戒指"&&r.Item.Cycle==3)==16 &&
                p.Steps.All(r=>r.Item==null||r.Lap>=r.Item.Cycle),"21 and 16 later rings, no early pickups");
            Check(p.Steps.Count(r=>r.Key.StartsWith("inf"))==15&&p.Steps.Count(r=>r.Title.StartsWith("原素碎片"))==11&&
                  p.Steps.Count(r=>r.Title.StartsWith("不死人遗骨"))==10,"infusions, flasks, bone shards");
            Check(p.Steps.Single(r=>r.Title=="银猫戒指").Lap==1 && p.Steps.Single(r=>r.Title=="郑重道谢").Lap==2 &&
                p.Steps.Single(r=>r.Title=="暗月誓约鞠躬").Lap==1,"preserve Sirris before offering");
            Check(p.Steps.Single(r=>r.Title=="吐岩").Lap!=p.Steps.Single(r=>r.Title=="哈维尔戒指").Lap,
                "one stray demon soul cannot pay for two rewards");
            state.Goal=1;state.Extras=true;
            var full=Plan();
            Console.WriteLine("Full route: "+full.Steps.Count+" steps through "+full.Steps.Max(r=>r.Lap));
            Check(full.Steps.Count(r=>r.Item!=null)==934&&full.Steps.Max(r=>r.Lap)<=4&&
                full.Steps.All(s=>s.Reason!="路线前置待核对"),"complete plan covers every collectible and both expansions");
            Check(full.Steps.GroupBy(r=>r.Identifier).All(g=>g.Count()==1),"deduplicate visits in a journey");
            Check(full.Steps.Where(s=>s.Item!=null&&book.Drops[s.Item.Id].Soul!=0)
                .GroupBy(r=>new{r.Lap,book.Drops[r.Item.Id].Soul}).All(g=>g.Count()==1),"soul budget across all exchanges");
            Check(full.Steps.Single(r=>r.Title=="密探大衣").Lap==full.Steps.Single(r=>r.Title=="摩利安刃剑").Lap &&
                !book.Roads["coat"].Body.Contains("交给侍女"),"coat is available without spending Orbeck's ashes");
            Check(full.Steps.First(r=>r.Key=="havel").Order<full.Steps.Single(r=>r.Title=="哈维尔头盔").Order &&
                  full.Steps.First(r=>r.Key=="grave").Order<full.Steps.Single(r=>r.Title=="果敢心").Order,
                  "boss-dependent items follow their rewards");
            Check(full.Steps.Single(r=>r.Title=="幽儿希卡圣铃").Order>full.Steps.Single(r=>r.Title=="暗月光剑").Order &&
                  full.Steps.Single(r=>r.Title=="隶兽盾").Lap>=2,"reserve offerings and first-lap bones");
            Check(full.Steps.Single(r=>r.Title=="孪生王子大剑").Lap==2,"combine only after both originals");
            state.Extras=false;state.Dlc=0;
            Check(Plan().Steps.All(r=>r.Item==null||r.Item.Dlc==0),"base game only");
            state=new HeroPlan{Goal=2,Lap=3,Tracked=new List<int>{Id("银猫戒指"),Id("郑重道谢")}};
            guest.Journey=3;
            state.Priority="heysel";
            p=Plan();
            Check(p.Conflict && p.Steps.Single(s=>s.Title=="银猫戒指").Lap==4&&
                p.Steps.Single(s=>s.Title=="郑重道谢").Lap==3,"choose Heysel before Sirris");
            guest.WatchersDefeated=true;
            p=Plan();
            Check(p.Steps.Single(s=>s.Title=="郑重道谢").Lap==4&&!p.Steps.Any(s=>s.Lap==3&&s.Key=="tongue"),
                "missed summon is postponed without leaving a conflicting offering");
            state.Tracked.Remove(Id("银猫戒指"));
            guest.WatchersDefeated=null;
            guest.Facts.Uncertain.Add("watchers");
            Check(Plan().Steps.Any(r=>r.Key=="heysel"&&r.Review),"uncertain boss requires verification");
            state.Deferred.Add("heysel");
            Check(Plan().Steps.Single(s=>s.Title=="郑重道谢").Lap==4,"manual delay propagates to reward");
            state.Deferred.Clear();
            guest.Add(Id("郑重道谢"),"动作已解锁");
            Check(Plan().Steps.Count==0,"completed tracking yields no mandatory journey");
            state.Tracked=new List<int>{Id("孪生王子大剑")};
            state.Seen.Add(Id("洛里安大剑"));
            guest.Facts.Goods[0x400002db]=1;
            Check(Plan().Steps.Count(r=>r.Item!=null&&r.Lap==3)==3,"consumed components reacquired, stock can fund another exchange");
            guest.Facts.Dead.Add("twins"); guest.Facts.Goods.Clear();
            Check(Plan().Steps.Single(r=>r.Title=="孪生王子大剑").Lap==5,"spent soul, two new rounds required");
            state=new HeroPlan{Lap=3,Goal=0};
            account.Unlocked=book.Trophies.Where(x=>x.Id!="gesture"&&x.Id!="all").Select(x=>x.Id).ToList();
            Check(Plan().Total==33 && Plan().Remaining==32,"offline confirmations prune only applicable goals");
            account.Unlocked.Clear();
            guest.Facts.Dead.Add("watchers");guest.Facts.Dead.Add("pontiff");
            p=Plan();
            Check(p.Steps.First(x=>x.Key=="usurp").Lap>3&&p.Steps.First(x=>x.Group=="结局").Key=="end",
                "missed Londor route moves, available ending takes its place");
            state.Ending="over";
            Check(Plan().Steps.Where(x=>x.Group=="结局").All(x=>x.Lap>3),"finished current ending");
            state.Ending="";
            var b=new byte[1280*91];
            void Mark(int k,int n)
            { var r=Reward.Flag(k,n,0,""); b[r.Offset]|=(byte)(1<<r.Bit); }
            Mark(0,6307);Mark(3,5);Mark(0,9922);
            var previous=new JourneyFacts();previous.ReadEvents(b,0);
            Check(previous.Victories.Contains("watchers")&&!previous.Dead.Contains("watchers") &&
                previous.Fires.Contains("高墙边塔")&&previous.Endings.Contains("end"),"past victories are not current-lap defeats");
            Mark(9,800);Mark(67,2100);Mark(18,800);Mark(15,800);Mark(67,2120);
            var f=new JourneyFacts();f.ReadEvents(b,0);
            Check(f.Dead.SetEquals(new[]{"watchers"})&&f.Uncertain.Contains("gundyr")&&f.Uncertain.Contains("pontiff"),
                "boss evidence cross-checked, ambiguous split pair not assumed");
            Mark(15,1); f=new JourneyFacts();f.ReadEvents(b,0);
            Check(f.Dead.Contains("pontiff")&&!f.Dead.Contains("aldrich"),"separate Irithyll bonfires corroborate the pair");

            var location=Path.Combine(root,"planning");
            JournalStore Fresh()=>new JournalStore(location);
            var store=Fresh();
            var clone=new Character{Name=guest.Name,Index=1,Journey=2,Level=10};
            string source=Path.Combine(root,"synthetic","roster");
            var saved=new DateTime(2026,10,2,12,30,0);
            void Bind(Character c,int minute=0)=>store.Bind(source,"sample"+minute,saved.AddMinutes(minute),c,
                db.Compare(c),new[]{guest,clone});
            Bind(guest);
            store.Account.Unlocked.Add("gesture");
            store.Plan.Completed.AddRange(new[]{"well","eyes","pledge"});
            store.Plan.Tracked.Add(Id("狼戒指"));store.Plan.Compact=true;store.Save();
            Check(!store.Failed&&Directory.GetFiles(location).Length==1,"local journal stored as a separate file");
            string file=Directory.GetFiles(location).Single();
            Check(!File.ReadAllText(file).Contains(guest.Name)&&!File.ReadAllText(file).Contains(source),"no name or path in journal");
            Bind(clone);
            Check(!store.Plan.Completed.Any()&&!store.Plan.Seen.Contains(Id("郑重道谢"))&&store.Account.Unlocked.Contains("gesture"),
                "same name separate slots, shared confirmations");
            store=Fresh(); Bind(guest);
            Check(!store.Failed&&!store.Pending&&store.Plan.Completed.Contains("well")&&store.Plan.Compact,
                "reload journal on restart");
            // Load a version-1 profile without the opt-in field, then round-trip
            // the new choice in the temporary test directory only.
            string legacy=File.ReadAllText(file).Replace("\"TryShade\":false,","").Replace(",\"TryShade\":false","");
            Check(!legacy.Contains("\"TryShade\""),"old journal fixture has no experimental option");
            File.WriteAllText(file,legacy);
            store=Fresh(); Bind(guest);
            var migrated=new Planner(book,store.Account,store.Plan,guest,db.Compare(guest));
            Check(!store.Failed && !store.Plan.TryShade && migrated.Passed("eyesPickup") && migrated.Passed("tongue") &&
                !migrated.Passed("pledge30") && !store.Plan.Completed.Contains("tongue"),"old hand-in and contribution load without persisting deductions");
            store.Plan.Goal=1;store.Plan.TryShade=true;store.Plan.Completed.Add("shadeStart1");store.Save();
            store=Fresh();Bind(guest);
            Check(store.Plan.TryShade && store.Plan.Completed.Contains("shadeStart1"),"current opt-in and progress survive restart");
            guest.Journey++; guest.Owned.Clear(); guest.Facts.Dead.Clear();
            Bind(guest,1);
            Check(!store.Pending&&!store.Plan.TryShade&&!store.Plan.Completed.Any()&&store.Plan.Seen.Contains(Id("郑重道谢"))&&store.Plan.Tracked.Count==1,
                "new cycle keeps collections and clears current steps");
            var raw=File.ReadAllText(file);
            Bind(guest,-1);
            Check(store.Pending&&File.ReadAllText(file)==raw,"rollback does not overwrite history");
            store.Choose(false);
            Check(!store.Plan.Seen.Contains(Id("郑重道谢"))&&store.Account.Unlocked.Contains("gesture"),"separate replacement character");
            guest.Name="新旅人"; Bind(guest,2); Check(store.Pending,"changed character identity requires choice");
            File.WriteAllText(file,"{bad record");
            store=Fresh(); Bind(guest);
            Check(store.Failed&&File.ReadAllText(file)=="{bad record","corrupt local progress preserved");
        }
    }
}
