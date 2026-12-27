using System.Linq;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void QuestFollowups(Itinerary map)
        {
            var db=map.Catalog;
            int Id(string name)=>db.Items.Single(x=>x.Name==name).Id;
            var c=new Character{Journey=3,HistoryReadable=true};
            HeroPlan Track(params string[] names)=>new HeroPlan{Lap=3,Goal=2,Tracked=names.Select(Id).ToList()};
            Planner Run(HeroPlan h)=>new Planner(map,new Journal(),h,c,db.Compare(c));
            QuestState Story(Planner p,string id)=>p.Stories.Single(q=>q.Story.Id==id);
            bool Now(Planner p,string key)=>p.Steps.Any(s=>s.Key==key && s.Lap==p.First);
            string Focus(Planner p,string id)=>string.Join(",",Story(p,id).Focus.Select(n=>n.Id));
            var helm=Track("上级骑士头盔");
            var aid=Run(helm);
            Check(Focus(aid,"Q02")=="anri,anri2,findAnri,horace,meet,saveAnri,assistAnri,anriSword,anriHollow,anriSet" &&
                aid.Steps.Last().RewardGates.SequenceEqual(new[]{"anriSet"}) && !Now(aid,"aldrich"),
                "Anri: assisting in another world does not require killing our own Aldrich or buying Horace's set");
            var sword=Run(Track("安里的直剑"));
            Check(!Now(sword,"anriHollow") && !Now(sword,"anriSet") && sword.Steps.Last().Where=="传火祭祀场" &&
                sword.Scheduled(map.Roads["anriSword"]).Timing.Kind==LimitKind.Hard &&
                sword.DueBefore(Story(sword,"Q02"),map.Roads["anriSword"],"kiln"),
                "Anri: the sword alone stops at Ludleth before the ritual");
            var marry=Track("上级骑士头盔","安里的直剑");
            marry.Ending="usurp";
            var wedding=Run(marry);
            Check(Now(wedding,"wedding") && Now(wedding,"anriSet") &&
                wedding.Pending(map.Roads["anriSet"]).SequenceEqual(new[]{"wedding"}) &&
                wedding.Steps.Single(s=>s.Title=="安里的直剑").RewardGates.SequenceEqual(new[]{"wedding"}) &&
                !wedding.Steps.Any(s=>s.Key=="anriSword" || s.Key=="saveAnri" || s.Key=="anriHollow") &&
                map.Calendar.For("Q02",Story(wedding,"Q02").FullChain).Last().Keys.Contains("anriSet"),
                "Anri: wedding unlocks the shop and altar sword without combat or Ludleth");
            c.Facts.Goods[0x400001ea]=8;
            Check(Focus(Run(helm),"Q02")=="anriSet","Anri: eight sigils leave just the shop visit");
            c.Facts.Goods.Clear();
            c.Add(Id("安里的直剑"),"背包");
            helm.Completed.AddRange(new[]{"anri","anri2","findAnri","horace","meet","saveAnri","assistAnri","aldrich"});
            var after=Run(helm);
            Check(Focus(after,"Q02")=="anriSword,anriHollow,anriSet" && !after.Passed("anriSword") &&
                after.NextQuest()?.Node.Id=="anriSword","Anri: old assistance record and a carried sword still require this journey's hand-in check");
            helm.Completed.Add("kiln");
            var late=Run(helm);
            Check(!Now(late,"anriHollow") && Story(late,"Q02").Check?.Id=="anriSword" &&
                late.Steps.Single(s=>s.Title=="上级骑士头盔").Lap==4,"Anri: after the kiln verify receipt before hunting");
            helm.Completed.Add("anriSword");
            var hollow=Run(helm);
            var hunt=hollow.Scheduled(map.Roads["anriHollow"]);
            Check(Focus(hollow,"Q02")=="anriHollow,anriSet" && hunt.InArea("熏烟湖") && hunt.InArea("幽邃教堂") &&
                hunt.Action.Contains("图纹盾") && hunt.Action.Contains("霍拉斯") && hunt.Location.Contains("幽邃教堂"),
                "Anri: verified receipt keeps both possible final locations available after the ritual");
            helm.Completed.Add("anriHollow");
            var shop=Run(helm);
            Check(Focus(shop,"Q02")=="anriSet" && !shop.Has(Id("上级骑士头盔")) &&
                !shop.Steps.Any(s=>s.Action.Contains("击败活尸")),"Anri: the fight unlocks a visit but never grants armor");
            helm.Completed.Remove("anriHollow");
            Check(Run(helm).NextQuest()?.Node.Id=="anriHollow","Anri: undo restores the missing encounter");

            foreach(var pair in new[]{
                ("Q02","horace","horaceSet","处刑者头盔"),("Q03","hodrick","hodrickLoot","黄昏盾"),
                ("Q03","oath","sunlessSet","薄暮面纱"),("Q04","leonEnd","leonSet","李奥纳德外衣"),
                ("Q09","morne","morneSet","摩恩头盔"),("Q19","tsorigBody","blackIronSet","黑铁头盔"),
                ("Q25","friede","friedeSet","修女风帽"),("Q29","shiraFight","shiraSet","希拉头冠")})
            {
                var h=Track(pair.Item4);
                h.Completed.Add(pair.Item2);
                var p=Run(h);
                Check(Focus(p,pair.Item1)==pair.Item3 && !Now(p,pair.Item2) &&
                    p.Steps.Last().RewardGates.SequenceEqual(new[]{pair.Item3}),
                    "completed encounter leaves one return visit for "+pair.Item4);
            }
            Check(!Now(Run(Track("银面具")),"leonSet") && !Now(Run(Track("漫烟特大剑")),"blackIronSet") &&
                !Now(Run(Track("狂王磔枪")),"shiraSet"),"direct drops never require a later clothing purchase");
            var greirat=Track("洛斯里克骑士大剑");
            greirat.Completed.AddRange(new[]{"firstback","cold","pontiff","aldrich"});
            Check(!Now(Run(greirat),"raid2"),"a farmable goal alone does not force an outing");
            c=new Character{Journey=3,HistoryReadable=true};
            foreach(var item in db.Items.Where(i=>i.Name!="洛斯里克骑士大剑")) c.Add(item.Id,"背包");
            greirat.Goal=0;greirat.Extras=true;
            var extra=Run(greirat);
            Check(Focus(extra,"Q06")=="raid2,return2" && Story(extra,"Q06").Missing==1 &&
                !Story(extra,"Q06").Required && !Now(extra,"raid3") && !Now(extra,"patches") &&
                extra.Scheduled(map.Roads["well"]).Action.Contains("已持有整套") &&
                extra.Scheduled(map.Roads["return2"]).Action.Contains("老恶魔王") &&
                extra.Steps.Single(s=>s.Title=="洛斯里克骑士大剑").RewardGates.SequenceEqual(new[]{"return2"}),
                "Greirat: optional second return for missing stock without buying duplicate armor or a fatal third outing");
            greirat.Extras=false;
            Check(!Now(Run(greirat),"raid2"),"achievement essentials do not risk Greirat for non-trophy gear");
            greirat.Goal=1;
            Check(Now(Run(greirat),"raid2"),"collection can use the second shop when the first return is confirmed");
            greirat.Completed.Add("dungeon");
            var blocked=Run(greirat);
            Check(!Now(blocked,"raid2") && blocked.Steps.Single(s=>s.Title=="洛斯里克骑士大剑").Where=="洛斯里克城",
                "Greirat: dungeon progress keeps the farming route instead of risking a late rescue");
            greirat.Completed.Add("return2");
            var back=Run(greirat);
            Check(!Now(back,"raid2") && !Now(back,"raid3") && back.Steps.Single(s=>s.Title=="洛斯里克骑士大剑").Where=="传火祭祀场",
                "Greirat: past return allows the shop without sending him back out");
        }
    }
}
