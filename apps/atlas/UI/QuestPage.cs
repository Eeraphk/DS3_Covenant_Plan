using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        bool InQuests=>page==4;
        static readonly Geometry WarningSign=Geometry.Parse("M12,2 L23,21 H1 Z M12,8 V14 M12,16 V18");
        static readonly Geometry CheckSign=Geometry.Parse("M2,12 L9,19 22,5");
        static readonly Geometry FocusSign=Geometry.Parse("M12,1 L23,12 12,23 1,12 Z M12,8 L16,12 12,16 8,12 Z");
        static readonly Geometry LockSign=Geometry.Parse("M4,10 H20 V22 H4 Z M7,10 V7 A5,5 0 0 1 17,7 V10 M12,14 V18");
        static readonly Geometry QuestionSign=Geometry.Parse("M12,2 A10,10 0 1 1 11.99,2 Z M8.5,9 A3.5,3.5 0 1 1 14,12 Q12,13 12,15 M12,17 V19");
        static readonly Geometry PenSign=Geometry.Parse("M3,21 L4,16 17,3 Q18,2 19,3 L21,5 Q22,6 21,7 L8,20 Z M14,6 L18,10 M4,16 L8,20 M12,21 H22");
        bool EditableQuest=>Current!=null && !book.Pending && !book.Failed;
        string StageTitle()
        {
            if(Current==null) return "全部支线";
            return plan.Progress.Column(edition)<0?"进度待核对":"已确认 · "+plan.Progress.Latest(edition);
        }
        string Before(string key)
        {
            if(key=="") return "";
            var s=itinerary.Roads[key].Title.Split('，')[0];
            return (s.StartsWith("击败")?s.Substring(2):s)+"前";
        }
        bool InScope(QuestState s)=>s.Included || s.Check!=null || s.Tracked || s.Queued || s.Story.Edition=="游戏本体" ||
            (hero.Dlc&(s.Story.Edition=="绘画世界"?1:2))!=0;
        Road DueAt(QuestState q,string id)=>Current!=null && q.ThisRound && InScope(q) && id!=""?
            q.Focus.FirstOrDefault(n=>plan.DueBefore(q,n,id)):null;
        bool CheckAt(QuestState q,string id)=>DueAt(q,id)!=null;
        bool HasReminders(Step s)=>page==1&&!s.Done&&!s.Deferred&&s.Lap==plan.First&&s.Item==null&&
            plan.Stories.Any(q=>CheckAt(q,s.Key));
        void AddReminder(Step s)
        {
            var matches=plan.Stories.Where(q=>CheckAt(q,s.Key)).ToList();
            var link=ActionLink("◇  推进前核对  "+matches.Count+" 条支线  →",true);
            string Summary(QuestState q)=>q.Story.Title+" · "+string.Join(" → ",
                q.Focus.Where(n=>plan.DueBefore(q,n,s.Key)).Select(n=>n.Id=="yuriaSummon"?
                    "召唤尤莉雅并让她生还":ShortAction(q,n)));
            link.ToolTip=string.Join("\n",matches.Select(Summary));
            link.Click+=(o,e)=>{
                positions[4]=new Bookmark{Section="gate",Milestone=s.Key,ListMode=true};
                Navigate(4);
            };
            NextLinks.Children.Add(link);
        }
        static bool PlanFilter(string key)=>key=="planned" || key=="must" || key=="optional";
        Road[] FilterSteps(QuestState s,string key)
        {
            switch(key)
            {
                case "urgent":return s.Focus.Where(s.AtRisk).ToArray();
                case "review":return s.FullChain.Where(s.PendingCheck).ToArray();
                case "must":return s.Focus.Where(n=>Mandatory(s,n)).ToArray();
                case "":case "finish":return s.Check==null?s.Focus:s.Focus.Concat(new[]{s.Check}).ToArray();
                case "planned":return s.ThisRound?s.Focus:s.FullChain;
                default:return s.FullChain;
            }
        }
        Road FirstInList(QuestState s)
        {
            string key=Position.Section;
            if(Current==null && !PlanFilter(key)) return s.FullChain.First();
            if(key=="gate") return DueAt(s,Position.Milestone)??s.Next;
            if(key=="urgent" || key=="review" || key=="must") return FilterSteps(s,key).FirstOrDefault()??s.Next;
            return s.Next;
        }
        bool MatchQuest(QuestState s,string section)
        {
            if(Current==null && section!="*" && !PlanFilter(section) && !QuestCalendar.Stages.ContainsKey(section)) return false;
            switch(section)
            {
                case "gate":return CheckAt(s,Position.Milestone);
                case "":return InScope(s) && (s.ThisRound || s.NeedsCheck);
                case "urgent":return s.Urgent && InScope(s);
                case "review":return s.NeedsCheck && InScope(s);
                case "planned":return Bands(s).Any(b=>assignments[b].Count>0);
                case "must":return s.Required && s.ThisRound;
                case "optional":return !s.Required&&!s.Complete&&!s.Settled;
                case "pin":return s.Tracked;
                case "spare":return s.Spare&&!s.Queued&&!s.Missed&&!s.Interrupted&&InScope(s);
                case "delayed":return s.Spare&&!s.Queued&&s.Missed&&InScope(s);
                case "added":return s.Queued;
                case "interrupted":return s.Spare&&!s.Queued&&!s.Missed&&s.Interrupted&&InScope(s);
                case "finish":return InScope(s) && (s.ThisRound || s.NeedsCheck);
                case "done":return s.Complete;
                case "paid":return s.Paid;
                case "*":return true;
                default:return s.Story.Edition==section;
            }
        }
        IEnumerable<Section> QuestSections()
        {
            Section Row(string key,string title)=>new Section{Key=key,Title=title,
                Number=plan.Stories.Count(s=>MatchQuest(s,key)).ToString()};
            if(Position.Milestone!="") yield return Row("gate",Before(Position.Milestone));
            yield return Row("","本轮待办");
            yield return Row("urgent","即将错过");
            yield return Row("review","待核对");
            yield return Row("pin","我的追踪");
            yield return Row("spare","路线取舍");
            yield return Row("delayed","手动延后");
            yield return Row("added","已追加周目");
            yield return Row("interrupted","本轮已中断");
            yield return Row("finish","换周目前");
            yield return Row("done","已完成");
            yield return Row("paid","奖励已齐");
            yield return Row("*","全部支线");
            yield return Row("planned","已入规划");
            yield return Row("must","必做支线");
            yield return Row("optional","可选支线");
            foreach(string group in itinerary.Quests.Select(q=>q.Edition).Distinct())
                yield return Row(group,group);
        }

        IEnumerable<DeskLine> QuestRows()
        {
            foreach(var s in plan.Stories.Where(q=>MatchQuest(q,Position.Section))
                .OrderByDescending(q=>q.Tracked).ThenByDescending(q=>q.Now).ThenByDescending(q=>q.Urgent)
                .ThenByDescending(q=>q.Required).ThenByDescending(q=>q.Review)
                .ThenBy(q=>q.Cutoff==""?int.MaxValue:itinerary.Roads[q.Cutoff].Rank)
                .ThenBy(q=>q.Next?.Rank??int.MaxValue).ThenBy(q=>q.Story.Id))
            {
                var q=s.Story;
                var node=FirstInList(s);
                string where=node==null?"":NodeLife(s,node).Card;
                string title=node?.Title.Replace(q.Title+" · ","")??"本轮任务已完成";
                if(s.Settled&&!s.Complete) title="奖励已齐，可追踪本轮剧情";
                if(s.PendingCheck(node)) title="核对 · "+title;
                if(s.Spare) title=HoldSummary(s);
                if(Current==null)
                {
                    yield return new DeskLine{Key=q.Id,Story=s,Title=q.Title,Subtitle=node?.Title??"路线预览",
                        Progress=s.FullChain.Length+" 步",Due=where,Icon=QuestMark.Data,Tag="路线预览",
                        Tone=PriorityColor("路线预览"),Search=StoryTerms(s)};
                    continue;
                }
                string tag=s.PendingCheck(node)?"待核对":s.Status;
                yield return new DeskLine{
                    Key=q.Id,Story=s,Title=(s.Tracked?"★  ":"")+WorkTitle(s),
                    Subtitle=title,Progress=WorkCount(s),
                    Due=s.ThisRound||s.NeedsCheck?where:"",
                    Icon=tag=="待核对"?QuestionSign:s.Settled||s.Complete?CheckSign:s.Spare?QuestMark.Data:s.Urgent||s.NeedsCheck?WarningSign:
                        s.NextRequired?FocusSign:!s.Ready?LockSign:QuestMark.Data,
                    Tag=tag,Tone=PriorityColor(tag=="进行中"?(s.NextRequired?"必做":"可选"):tag),
                    Search=StoryTerms(s)
                };
            }
        }

        Button ActionLink(string label,bool accent=false)
        {
            var link=new Button{Style=(Style)FindResource("Flat"),HorizontalContentAlignment=HorizontalAlignment.Left,
                Padding=new Thickness(2,5,2,5),Foreground=Ink.Brush(accent?"#FFBB82":"#E8D3AA"),
                Content=new TextBlock{Text=label,TextWrapping=TextWrapping.Wrap}};
            System.Windows.Automation.AutomationProperties.SetName(link,label);
            return link;
        }
        void PinQuest(object sender,RoutedEventArgs e)
        {
            var s=Picked?.Story;
            if(s==null||!EditableQuest) return;
            HeroPlan.Set(hero.PinnedQuests,s.Story.Id,!s.Tracked);
            if(!CalendarVisible && !s.Tracked && Position.Query=="") Position.Section="pin";
            if(s.Tracked && Position.Section=="pin") Position.Section="*";
            SavePlan();
        }

        void AppendStory(object sender,RoutedEventArgs e)
        {
            var s=Picked?.Story;
            if(s==null||!EditableQuest) return;
            string id=s.Story.Id;
            if(hero.ExtraJourneys.Contains(id))
            {
                hero.ExtraJourneys.Remove(id);
                SavePlan();return;
            }
            var preview=hero.WithExtra(id);
            var trial=new Planner(itinerary,book.Account,preview,Current,entries);
            var queued=trial.Stories.Where(q=>q.Queued).Select(q=>q.Story.Id).ToList();
            if(!preview.ExtraJourneys.All(queued.Contains))
            {
                MessageBox.Show(this,"与已追加的路线冲突，请先核对已追加支线。","可选补漏");return;
            }
            var newSteps=trial.Steps.Where(r=>r.Lap==trial.AddedLap).ToList();
            var final=newSteps.FirstOrDefault(r=>r.Group=="结局");
            var message="将「"+s.Story.Title+"」加入"+RoundTitle(trial.AddedLap)+"，该轮共 "+newSteps.Count+
                " 步。"+(final==null?"":"\n结局  "+final.Title)+"\n"+s.Story.Caution+"\n\n确认加入本地规划？";
            if(MessageBox.Show(this,message,"追加周目",MessageBoxButton.YesNo,MessageBoxImage.Question,
                MessageBoxResult.No)!=MessageBoxResult.Yes) return;
            hero.ExtraJourneys.Add(id);
            SavePlan();
        }

        void ConfirmStory(object sender,RoutedEventArgs e)
        {
            var story=Picked?.Story;
            if(story==null) return;
            var node=SelectedNode(story);
            if(node!=null && !FutureView(story) && story.CanConfirm(node)) ChangeNode(node.Id,false);
        }

        void CheckShop(bool undo)
        {
            if(!EditableQuest) return;
            if(undo) hero.Completed.RemoveAll(k=>k=="paleShop" || k.StartsWith("shop/"));
            else foreach(string key in plan.ShopConfirmations) HeroPlan.Set(hero.Completed,key,true);
            hero.Deferred.Remove("paleShop");
            linkedStep=null;
            SavePlan();
        }

        void ChangeNode(string key,bool defer)
        {
            if(!EditableQuest) return;
            linkedStep=null;
            calendarFocus=CalendarFocus.Inspect;
            if(key=="paleShop" && !defer)
            {
                if(plan.Passed(key) || Picked?.Story?.CanConfirm(itinerary.Roads[key])==true) CheckShop(plan.Passed(key));
                return;
            }
            var list=defer?hero.Deferred:hero.Completed;
            bool adding=!list.Contains(key);
            if(adding && plan.Passed(key)) return;
            if(adding && !defer && !(Picked?.Story?.CanConfirm(itinerary.Roads[key])??false)) return;
            if(adding && !defer && Itinerary.Finals.Contains(key)) hero.Completed.RemoveAll(Itinerary.Finals.Contains);
            HeroPlan.Set(list,key,adding);
            if(adding) (defer?hero.Completed:hero.Deferred).Remove(key);
            plan.RecordOuting(key,hero.Completed.Contains(key));
            SavePlan();
        }

        bool FutureView(QuestState s)=>s.Queued && (!s.ThisRound ||
            (CalendarVisible?FilterKeys[GuideScope.SelectedIndex]=="added" ||
                linkedStep!=null && linkedStep.EndsWith("@"+plan.AddedLap,StringComparison.Ordinal):Position.Section=="added"));

        void DescribeQuest(QuestState s)
        {
            var q=s.Story;
            var node=SelectedNode(s);
            var display=DisplayChain(s);
            LineName.Text=WorkTitle(s);
            LinkToRoute(s,CalendarVisible?selectedBand:null);
            bool queued=hero.ExtraJourneys.Contains(q.Id);
            QuestOpen.Visibility=VisibleIf(!queued&&(!s.Complete||s.Tracked));
            QuestOpen.ToolTip=EditableQuest?"优先加入本轮兼容的任务步骤":"先检测并确认角色";
            QuestOpen.Content=s.Tracked?"取消追踪":"追踪任务";
            QuestOpen.IsEnabled=AppendQuest.IsEnabled=EditableQuest;
            AppendQuest.Visibility=VisibleIf(queued||s.Spare);
            AppendQuest.Content=queued?"取消追加":"追加周目";
            Timeline.Visibility=Visibility.Visible;
            var next=s.Next;
            bool future=FutureView(s);
            bool action=!future && node!=null && node==next && (s.ThisRound||s.NeedsCheck);
            bool done=node!=null && plan.Passed(node.Id);
            var life=node==null?null:NodeLife(s,node);
            var limit=life?.Marker;
            bool previous=node!=null && !s.Chain.Contains(node) && !done;
            string status=Current==null?"路线预览":future?"已排入"+RoundTitle(plan.AddedLap):previous?"前置待核对":
                s.Settled?"奖励已齐":s.Spare?s.Status:s.PendingCheck(node)?"待核对":action?s.Status:!s.Active(node)?"未排入本轮":"后续步骤";
            bool verify=node!=null && node==s.Check && !future;
            if(Current!=null && node!=null)
                PlaceTag.Foreground=Ink.Brush(PriorityColor(verify||done&&plan.Conflicting(node.Id)?"待核对":future?"已追加周目":Priority(s,node)));
            PlaceTag.Text=Current==null?"路线预览":done && !future?(plan.Conflicting(node.Id)?"待核对 · 记录不一致":
                plan.Inferred(node.Id)?"本轮进度 · 推断":node.Id=="paleShop" && plan.ShopSkipped?"无需补买":"本轮已完成"):
                verify?(plan.Conflicting(limit.Event)?"待核对   ·   记录不一致":"待核对   ·   已过截止"):
                (!future && (node==null?s.Required:Mandatory(s,node))?"必做支线":"可选支线")+"   ·   "+status;
            if(node!=null && Scoped(s) && display.Contains(node))
                PlaceTag.Text+="\n本轮第 "+Ordinal(s,node)+" 步   ·   原剧情第 "+(Array.IndexOf(s.FullChain,node)+1)+" 步";
            if(Current!=null && !future && node!=null && s.Active(node))
            {
                string purpose=plan.Purpose(node);
                if(purpose!="") PlaceTag.Text+="\n目标  "+purpose;
            }
            TaskHeadline.Text=node==null?"本轮任务已完成":(verify?"核对 · ":"")+node.Title.Replace(q.Title+" · ","");
            if(done && !future && node.Id=="tongue") TaskHeadline.Text="已计入本轮贡献，无需重复献舌";
            Say(LineLocation,node==null?"":plan.Location(node));
            if(life!=null) ShowLife(node,life);
            Instruction.Text=node==null?"":future?node.Body:verify?node.Id=="heysel"?
                "在动作栏查「郑重道谢」。以前学会的只记录动作，本轮确实召唤过再确认召唤。":
                "本轮在"+limit.Name+"前做过这一步吗？":done?plan.Source(node.Id)+(plan.Inferred(node.Id)?
                "。如有出入，请核对原始记录。":""):plan.ActionText(node);
            string prior=node==null?"":previous?"后续步骤已有记录，无法反推此前是否完成。":done?"":s.Missed?"本轮已延后，可在步骤中撤销。":s.Settled?"可追踪本轮剧情。":
                future?"已追加到"+RoundTitle(plan.AddedLap)+"。":s.Spare?s.Conflict:s.PendingCheck(node)?s.ReviewNotes[node]:action && s.Hint!=""?s.Hint:
                Current!=null && !s.Active(node)?"本轮未安排这一步。需要完整剧情时可追踪支线。":plan.BeforeAction(node);
            Say(Condition,verify?s.ReviewNotes[node]+" 仅在确定做过时确认。":prior);
            if(CalendarVisible) GuidePrerequisite(s,node);
            Say(Deadline,s.Spare&&!s.Queued&&!s.Missed&&q.Id=="Q03"?
                "贡献 1 个发青舌头就会中断希里丝支线。洗点和改变外貌不算贡献。":
                !done && !verify && node!=null?plan.ImmediateRisk(node):"");
            ConfirmQuest.Visibility=VisibleIf(EditableQuest && !future && node!=null && s.CanConfirm(node));
            ConfirmQuest.Content=node?.Id=="paleShop"?"已核对":node?.Id=="exchange"?"已核对清单":s.PendingCheck(node)?"确认做过":(node?.Id=="pledge" || node?.Id=="pledge30")?"本轮已贡献":"标记完成";
            if(q.Id=="Q22")
            {
                if(node?.Id=="exchange" && (!done || future) && !verify && Instruction.Text==node.Body)
                    Instruction.Text="例如 "+itinerary.NestRewards[NestTrade.Bracelets].Pair+"。"+node.Body;
                NestList(future?plan.AddedLap:plan.First);
            }
            if(verify && EditableQuest)
            {
                if(node.Id=="heysel" && !plan.Has(0x60000010))
                {
                    ConfirmQuest.Content="本轮召唤过";
                    var learned=ActionLink("已学会郑重道谢 · 只记录动作",true);
                    learned.Click+=(o,e)=>{
                        if(!EditableQuest) return;
                        HeroPlan.Set(hero.Manual,0x60000010,true);
                        hero.Deferred.Remove(Step.For(0x60000010));
                        linkedStep=null;
                        SavePlan();
                    };
                    Timeline.Children.Add(learned);
                }
                var skip=ActionLink("本轮错过");
                skip.Click+=(o,e)=>ChangeNode(node.Id,true);
                Timeline.Children.Add(skip);
            }
            if(s.Spare && !s.Queued && !s.Missed && !s.Interrupted && (q.Id=="Q03"||q.Id=="Q14") && plan.Conflict)
            {
                var choice=ActionLink("查看本轮支线优先顺序  →",true);
                choice.Click+=(o,e)=>{ Navigate(1);ShowChoices(ConflictButton,e); };
                Timeline.Children.Add(choice);
            }
            if(CalendarVisible && node!=null)
            {
                var controls=new WrapPanel();
                void Go(string text,Road target,CalendarFocus focus=CalendarFocus.Inspect)
                {
                    var b=ActionLink(text,true);
                    b.Margin=new Thickness(0,0,12,0);
                    b.ToolTip=NodeInfo(s,target);
                    b.Click+=(o,e)=>OpenNode(s,target,focus);
                    controls.Children.Add(b);
                }
                int index=Array.IndexOf(display,node);
                if(index>0) Go("‹ 上一步",display[index-1]);
                if(node.AlternateFire=="") Go("定位营火",node,CalendarFocus.Fire);
                else
                {
                    Go("已报信 · 熏烟湖",node,CalendarFocus.Fire);
                    Go("未报信 · 幽邃教堂",node,CalendarFocus.AlternateFire);
                }
                if(limit.Kind!=LimitKind.None)
                    Go(limit.Kind==LimitKind.Branch?"定位分支":limit.Kind==LimitKind.Suggested?"定位建议节点":"定位截止",node,CalendarFocus.Deadline);
                if(index>=0 && index+1<display.Length)
                {
                    var after=display[index+1];
                    if(after.AlternateFire=="" && scale.Returns(s.FullChain,after))
                        Go("折返 "+after.Fire+" ›",after,CalendarFocus.Fire);
                    else Go("下一步 ›",after);
                }
                Timeline.Children.Add(controls);
            }
            var pane=SectionPane(Timeline,"steps",Current==null?"全部步骤    "+display.Length:
                (Scoped(s)?"本轮步骤    ":"完整步骤    ")+display.Count(n=>plan.Passed(n.Id))+" / "+display.Length);
            foreach(var n in display)
            {
                bool passed=plan.Passed(n.Id),manual=n.Id=="paleShop"?passed&&plan.ShopConfirmed:hero.Completed.Contains(n.Id),
                    delay=hero.Deferred.Contains(n.Id);
                bool current=Current!=null && n==next && (s.ThisRound||s.NeedsCheck);
                var row=new StackPanel{Margin=new Thickness(12,0,0,6)};
                var line=new Border{BorderBrush=Ink.Brush(passed?"#68877D":current?"#E3884D":"#50473C"),
                    Margin=new Thickness(4,0,0,0),BorderThickness=new Thickness(2,0,0,0),Child=row};
                pane.Children.Add(line);
                string mark=passed?"✓  ":delay?"↷  ":current?"◆  ":"◇  ";
                row.Children.Add(new TextBlock{Text=mark+n.Title.Replace(q.Title+" · ",""),TextWrapping=TextWrapping.Wrap,
                    FontSize=15,Foreground=Ink.Brush(passed?"#A5D1BA":current?"#FFC388":"#DFD7CC"),
                    ToolTip=plan.ActionText(n),Margin=new Thickness(0,1,0,2)});
                var window=NodeLife(s,n);
                string state=passed && !future?plan.StatusOf(n.Id):plan.Location(n)+
                    (Current!=null && !future && !current && !s.Active(n)?"   ·   未排入本轮":"");
                row.Children.Add(new TextBlock{Text=state+"\n"+window.Due+"\n"+window.After,
                    FontSize=13,Foreground=Ink.Brush("#D5C4AB"),TextWrapping=TextWrapping.Wrap,ToolTip=window.Text});
                if(!EditableQuest || passed&&!manual || !s.Chain.Contains(n)&&!manual) continue;
                var actions=new WrapPanel();
                row.Children.Add(actions);
                void Control(string label,bool skip)
                {
                    var b=ActionLink(label,!skip);b.Margin=new Thickness(0,0,10,0);
                    b.Click+=(o,e)=>ChangeNode(n.Id,skip);
                    actions.Children.Add(b);
                }
                if(delay) Control("撤销延后",true);
                else if(manual) Control("撤销标记",false);
                else if(!future)
                {
                    if(n!=node && s.CanConfirm(n)) Control(s.PendingCheck(n)?"确认做过":(n.Id=="pledge" || n.Id=="pledge30")?"本轮已贡献":"标记完成",false);
                    if(!(verify && n==node) && (n==next||n.Until!="")) Control(plan.Limit(s,n).Kind==LimitKind.Hard?"本轮错过":"延至下轮",true);
                }
            }
            if(q.Id=="Q15" && !future)
            {
                if(plan.ShowShadeOption)
                {
                    var choice=ActionLink("白影装备和动作 · 同一周目获取设置  →",true);
                    choice.Click+=(o,e)=>{ Navigate(1);ShowChoices(ConflictButton,e);ShadeOptions.BringIntoView(); };
                    Timeline.Children.Add(choice);
                }
                if(plan.ShadeSelected || plan.NeedsPeace)
                    Timeline.Children.Add(new TextBlock{Text=plan.ShadeNote,Style=(Style)FindResource("Note")});
            }
            if(node!=null && !future && s.ThisRound)
                foreach(var other in plan.Stories.Where(peer=>peer!=s && peer.ThisRound &&
                    peer.FullChain.Contains(node) && (peer.Active(node) || s.Active(node))))
                {
                    var shared=ActionLink("共用这一步 · 查看"+other.Story.Title+"  →",true);
                    shared.Click+=(o,e)=>EnterStory(other);
                    Timeline.Children.Add(shared);
                }
            var guide=SectionPane(Timeline,"guide","完整攻略与分支");
            guide.Children.Add(new TextBlock{Text=q.Guide,Style=(Style)FindResource("Reading")});
            if(q.Caution!="") guide.Children.Add(new TextBlock{Text=q.Caution,Style=(Style)FindResource("Note")});
            if(q.Rewards.Count==0 || q.Id=="Q22") return;
            var rewards=SectionPane(Timeline,"rewards","全部关联奖励    "+(q.Rewards.Count-s.Missing)+" / "+q.Rewards.Count);
            foreach(int id in q.Rewards.OrderBy(plan.Has).ThenBy(id=>id))
            {
                var reward=ActionLink((plan.Has(id)?"✓  ":"◇  ")+catalog.ById[id].DisplayName,!plan.Has(id));
                BindDeskItem(reward,catalog.ById[id],"reward/"+id);
                rewards.Children.Add(reward);
            }
        }
    }
}
