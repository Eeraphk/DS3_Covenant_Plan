using System;
using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void EncounterTests(Itinerary map)
        {
            var db=map.Catalog;
            var c=new Character{Journey=2,HistoryReadable=true};
            var h=new HeroPlan{Lap=2,Goal=2};
            Planner Run()=>new Planner(map,new Journal(),h,c,db.Compare(c));
            Planner Track(string name)
            {
                h.Tracked.Clear();
                h.Tracked.Add(db.Items.Single(i=>i.Name==name).Id);
                return Run();
            }
            Step Now(Planner p,string key)=>p.Scheduled(map.Roads[key]);
            bool Linked(Planner p,string key,string prior)=>Now(p,key)?.Predecessors.Contains(prior)==true;
            var yuria=Track("暗胧");
            Check(Linked(yuria,"cinder","yuriaSummon") && Linked(yuria,"yuriaSummon","wedding") &&
                Linked(yuria,"yuriaEnd","usurp") && Now(yuria,"cinder").Action.Contains("活到胜利") &&
                Now(yuria,"yuriaSummon").DisplayLimit.Kind==LimitKind.Hard,
                "Yuria's summon belongs before the final battle, pickup after the ending");
            h.Tracked.Add(db.Items.Single(i=>i.Name=="黑色腿甲").Id);
            h.Completed.AddRange(new[]{"wedding","kiln","cinder"});
            var past=Run();
            Check(Now(past,"yuriaSummon")==null && past.Stories.Single(q=>q.Story.Id=="Q01").Check?.Id=="yuriaSummon" &&
                past.Steps.Single(s=>s.Title=="暗胧").Lap==3,
                "a missed summon prompts a check rather than another current-lap final battle");
            h.Completed.Add("usurp");
            var post=Run();
            Check(Now(post,"yuriaEnd")!=null && !post.Passed("yuriaSummon") &&
                Now(post,"yuriaEnd").Action.Contains("祭祀场"),"after usurpation check the spot, never infer a surviving summon");
            h.ResetJourney();h.Ending="usurp";
            var ending=Track("拟态");
            Check(Now(ending,"usurp")!=null && Now(ending,"yuriaSummon")==null &&
                !Now(ending,"cinder").Action.Contains("尤莉雅"),"ending alone does not require Yuria's equipment route");
            h.ResetJourney();
            var blade=Track("摩利安刃剑");
            Check(Linked(blade,"morionPact","orbeck") && Linked(blade,"morionPact","yuria") &&
                Linked(blade,"scholar","morionPact") && Linked(blade,"morion","twins") &&
                Linked(blade,"morion","morionPact"),"accept the Morion commission before the sorcerer leaves");
            Check(Now(Track("密探大衣"),"morionPact")==null,"the coat alone does not enlist Yuria");
            h.Completed.Add("yuria");c.Facts.Goods[0x40000840]=1;
            var ashes=Track("摩利安刃剑");
            Check(Now(ashes,"morionPact").Review && Now(ashes,"morion").Action.Contains("已有欧贝克的骨灰") &&
                Now(ashes,"morion").Where=="传火祭祀场" && Now(ashes,"orbeck")==null &&
                Now(ashes,"scholar")==null && Now(ashes,"twins")==null && !ashes.Passed("morionPact"),
                "carried ashes prompt a commission check without replaying recruitment or assuming an agreement");
            c.Facts.Goods.Clear();h.ResetJourney();
            var shield=Track("霍克伍德盾");
            Check(Linked(shield,"hawkGift","watchers") && Linked(shield,"hawkShield","hawkGift") &&
                Now(shield,"hawkShield").Action.Contains("重新传送"),"the shield follows the ring and a shrine refresh");
            h.Completed.Add("grass");
            var gone=Run();
            Check(Now(gone,"hawkGift")==null && Now(gone,"hawkShield").Action.Contains("已离开") && !gone.Passed("hawkGift"),
                "a departed Hawkwood is not called back and his gift is not inferred");
            h.ResetJourney();h.Tracked.Clear();h.PinnedQuests.AddRange(new[]{"Q05","Q08","Q10","Q24","Q26","Q29"});
            var linked=Run();
            Check(Linked(linked,"yhorm","cell") && Linked(linked,"onionEnd","yhorm") &&
                Linked(linked,"oldking","cuculus") && Linked(linked,"cage","oldking"),
                "Yhorm and Old Demon King protect the companion before combat, then release loot");
            Check(Linked(linked,"friede","crow") && Linked(linked,"crowGift","friede") &&
                Linked(linked,"midir","shira") && Linked(linked,"shiraEnd","midir") &&
                Linked(linked,"awaken","shiraEnd"),"DLC conversations, fights and return visits remain in order");
            Check(Linked(linked,"sage","scroll") && linked.DueBefore(linked.Stories.Single(q=>q.Story.Id=="Q08"),
                map.Roads["scroll"],"sage"),"a scroll is reserved before the next boss after recruitment");
            Check(Linked(linked,"scholar","seller") && Now(linked,"scholar").Warning.Contains("戒指"),
                "check Orbeck's gifts before buying out the shop");
            h.Completed.Add("scroll");
            Check(!Linked(Run(),"sage","scroll"),"a delivered scroll releases the reminder immediately");
            h.Completed.Clear();h.Completed.Add("scholar");
            var learned=Run();
            Check(learned.Passed("scroll") && learned.Passed("orbeck") && learned.Passed("jailer") &&
                !learned.Passed("seller") && Now(learned,"seller").Review,
                "finishing all scrolls leaves only a separate check of the gifts");
            // Test each quest on its own as well as in a mixed route. Advance one
            // checkpoint at a time and check the recalculated order, not TSV ranks.
            int samples=0;
            var ids=new HashSet<string>();
            foreach(var story in map.Quests)
            {
                h.ResetJourney();
                h.PinnedQuests.Add(story.Id);
                if(story.Id=="Q01") h.Ending="usurp";
                if(story.Id=="Q23") h.Ending="end";
                var original=Run().Stories.Single(q=>q.Story==story).Chain;
                foreach(var n in original)
                {
                    var plan=Run();
                    var ordered=new HashSet<string>();
                    foreach(var step in plan.Steps.Where(s=>s.Lap==plan.First))
                    {
                        if(!step.Predecessors.All(ordered.Contains) || !ordered.Add(step.Key) ||
                            step.DisplayLimit.Kind==LimitKind.Hard && ordered.Contains(step.DisplayLimit.Event))
                            throw new Exception("Encounter order "+story.Id+" at "+n.Id+" / "+step.Key);
                        if(step.Item==null && step.DisplayLimit.Kind==LimitKind.Hard &&
                            Now(plan,step.DisplayLimit.Event)!=null && !Linked(plan,step.DisplayLimit.Event,step.Key))
                            throw new Exception("Missing protection "+story.Id+" at "+n.Id+" / "+step.Key);
                    }
                    var state=plan.Stories.Single(q=>q.Story==story);
                    if(state.Focus.Any(r=>plan.Passed(r.Id) || !ordered.Contains(r.Id)))
                        throw new Exception("Stale checklist "+story.Id+" at "+n.Id);
                    if(!plan.Passed(n.Id))
                    {
                        if(!ordered.Contains(n.Id) && state.Check!=n)
                            throw new Exception("Missing planned step "+story.Id+" at "+n.Id);
                        plan.RecordOuting(n.Id,true);
                        h.Completed.Add(n.Id);
                    }
                    ids.Add(story.Id);
                    samples++;
                }
            }
            Check(ids.Count==34 && ids.SetEquals(map.Quests.Select(q=>q.Id)),
                "34 individual story paths rechecked at "+samples+" successive checkpoints");
            int pairs=0;
            for(int i=0;i<map.Quests.Count;i++)
            for(int j=i+1;j<map.Quests.Count;j++)
            {
                h.ResetJourney();
                h.PinnedQuests.AddRange(new[]{map.Quests[i].Id,map.Quests[j].Id});
                if(h.PinnedQuests.Contains("Q01")) h.Ending="usurp";
                else if(h.PinnedQuests.Contains("Q23")) h.Ending="end";
                var mixed=Run();
                var order=new HashSet<string>();
                foreach(var s in mixed.Steps.Where(s=>s.Lap==mixed.First))
                {
                    if(!s.Predecessors.All(order.Contains) || !order.Add(s.Key) ||
                        s.DisplayLimit.Kind==LimitKind.Hard && order.Contains(s.DisplayLimit.Event))
                        throw new Exception("Pair "+string.Join("/",h.PinnedQuests)+" order at "+s.Key);
                }
                foreach(var q in mixed.Stories.Where(s=>s.ThisRound))
                    if(q.Focus.Any(n=>!order.Contains(n.Id) || mixed.Passed(n.Id)))
                        throw new Exception("Pair "+string.Join("/",h.PinnedQuests)+" stale task "+q.Story.Id);
                var guide=mixed.NextQuest();
                if(guide!=null && !guide.Verify && !order.Contains(guide.Node.Id))
                    throw new Exception("Pair "+string.Join("/",h.PinnedQuests)+" missing guide "+guide.Node.Id);
                pairs++;
            }
            Check(pairs==561,"all 561 pairs of pinned stories preserve order and active checklist membership");
        }
    }
}
