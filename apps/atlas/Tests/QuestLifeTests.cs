using System;
using System.Linq;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void LifeTests(Itinerary book)
        {
            var db=book.Catalog;
            var c=new Character{Journey=3,Level=120,HistoryReadable=true};
            var hero=new HeroPlan{Lap=3,Goal=2,Dlc=3};
            c.Facts.Dead.UnionWith(new[]{"gundyr","vordt","sage"});
            c.Facts.Goods[0x400001ea]=5;
            foreach(var item in db.Items.Where(i=>i.Set!="白影")) c.Add(item.Id,"背包");
            hero.Tracked.Add(db.Items.Single(x=>x.Name=="微笑面具").Id);
            Planner Run()=>new Planner(book,new Journal(),hero,c,db.Compare(c));
            var route=Run();
            var distinct=book.Quests.SelectMany(q=>q.Nodes).Distinct().Select(k=>book.Roads[k]).ToList();
            Check(route.Stories.Count==34 && distinct.Count==156 &&
                book.Roads.Values.Count(n=>n.Life!=null)==distinct.Count &&
                distinct.All(n=>n.Life!=null && n.Life.Card.Length<=9),
                "all story actions and alternate paths have exactly one lifecycle");
            foreach(var q in route.Stories)
            foreach(var id in q.Story.Nodes)
            {
                var w=route.Life(q,book.Roads[id]);
                if(w.Text.Contains("未确认固定截止") || !w.After.Contains("结局后") ||
                   w.Start.Length<6 || w.Due.Length<4 || w.Recovery.Length<6 || w.Card.Length<3)
                    throw new Exception("Missing lifecycle "+q.Story.Id+" "+id);
            }
            Check(true,"all shared references have an opening, deadline, post-game rule and recovery");
            var shade=route.Stories.Single(q=>q.Story.Id=="Q15");
            NodeWindow Life(string id)=>route.Life(shade,book.Roads[id]);
            Check(route.ShopSkipped && new[]{"paleSoul","healSigil","paleInv"}.All(id=>
                Life(id).Marker.Kind==LimitKind.Hard && Life(id).Marker.Event=="watchers" &&
                Life(id).Due.Contains("最晚 · 击败深渊监视者前") && route.DueBefore(shade,book.Roads[id],"watchers")) &&
                Life("pale2").Marker.Event=="pontiff" && Life("paleSet").After.Contains("两次入侵") &&
                route.Limit(shade,book.Roads["healSigil"]).Kind==LimitKind.Suggested &&
                route.Scheduled(book.Roads["healSigil"]).Tag=="易错过" &&
                route.Scheduled(book.Roads["paleSoul"]).Warning.Contains("最晚 · 击败深渊监视者前"),
                "Farron setup shares a deadline without turning healing into an independent lockout");
            var fire=route.Stories.Single(q=>q.Story.Id=="Q23");
            Check(route.Life(fire,book.Roads["paleSoul"]).Marker.Kind==LimitKind.None &&
                route.Life(fire,book.Roads["paleSoul"]).After.StartsWith("结局后可做") &&
                route.DueBefore(fire,book.Roads["eyes"],"end") && !route.DueBefore(fire,book.Roads["eyes"],"cinder"),
                "the Fire Keeper and the first Pale Shade invasion have independent windows");
            Check(Life("scroll").Due.Contains("第 4 位首领") && Life("raid1").Due.Contains("最后一位") &&
                Life("ludleth").After.Contains("仍能在王座炼成") && Life("bridgeLoot").After.Contains("教宗战前") &&
                Life("cuculus").After.Contains("可选首领") && Life("dunnel").After.Contains("已败也可触发"),
                "relative boss counters, late pickups, optional bosses and post-DLC exceptions");
            c.Facts.Endings.Add("end");
            hero.Completed.Add("cinder");
            route=Run();
            Check(!Life("end").Check && !Life("eyes").Check && !Life("usurp").Check &&
                Life("end").Due.Contains("决定本轮结局"),"final battle and historic endings are not current ending selection");
            hero.Ending="over";
            route=Run();
            Check(Life("end").Check && Life("eyes").Check && Life("paleInv").Check &&
                !Life("paleSet").Check && !Life("shira").Check && !Life("mound").Check &&
                !Life("dunnel").Check && !Life("cuculus").Check &&
                !route.Passed("paleInv") && !route.Passed("paleSet") && !route.Passed("ludleth"),
                "post-game checks never prove completion or close optional and DLC gates");
            Check(!route.Life(null,book.Roads["end"],4).Check && Life("paleSoul").After.StartsWith("结局后可做"),
                "a finished journey cannot leak into the next one or close unbounded operations");
            hero.Completed.Add("awaken");hero.Completed.Add("oldking");
            route=Run();
            Check(Life("shira").Check && Life("cuculus").Check && !Life("cage").Check &&
                Life("shira").After.StartsWith("结局后不能补") && Life("cuculus").After.StartsWith("结局后不能补") &&
                Life("cage").After.StartsWith("结局后可补") && Life("ledo").Recovery.Contains("重置教堂之枪") &&
                !Life("shiraFight").Check && !Life("hagLoot").Check && !Life("midir").Check,
                "DLC and optional encounters use their own gates, never the pickup's timing");
            hero.Completed.Clear();hero.Ending="";
            route=Run();
            Check(!Life("end").Check && !Life("shira").Check && !Life("cuculus").Check,
                "removing the manual ending and boss markers restores the windows");
            hero.Completed.Add("link");
            route=Run();
            Check(Life("end").Check && !Life("end").After.Contains("可补") && !Life("dunnel").Check,
                "a confirmed ending closes other endings only for the same journey");
        }
    }
}
