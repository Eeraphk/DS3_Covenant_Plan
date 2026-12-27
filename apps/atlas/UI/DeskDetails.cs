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
        readonly Dictionary<string,Button> deskLinks=new Dictionary<string,Button>();
        readonly Dictionary<string,(StackPanel body,Action<bool> expand)> detailSections=
            new Dictionary<string,(StackPanel,Action<bool>)>();

        void BindDeskItem(Button button,Item item,string key)
        {
            deskLinks.Add(key,button);
            button.Click+=(sender,e)=>OpenItem(item,key);
        }
        StackPanel SectionPane(Panel parent,string key,string title)
        {
            var body=new StackPanel();
            var toggle=ActionLink(title+"   ＋");
            void Expand(bool show)
            {
                body.Visibility=VisibleIf(show);
                toggle.Content=title+(show?"   －":"   ＋");
            }
            Expand(false);
            toggle.Click+=(o,e)=>Expand(body.Visibility!=Visibility.Visible);
            parent.Children.Add(toggle);parent.Children.Add(body);
            detailSections.Add(key,(body,Expand));
            return body;
        }
        void RestoreDesk(IndexView origin)
        {
            if(!Desk.IsVisible || Picked?.Key!=origin.DeskKey) return;
            foreach(string key in origin.Expanded)
                if(detailSections.TryGetValue(key,out var section)) section.expand(true);
            // Replanning or a resize can move a reward within the expanded list.
            // Anchor the exact source button, falling back to the old scroll position.
            DeskScroll.UpdateLayout();
            double offset=origin.DeskOffset;
            if(origin.Link!=null && deskLinks.TryGetValue(origin.Link,out var link) && link.IsVisible)
            {
                double top=Math.Max(0,Math.Min(origin.LinkY,DeskScroll.ViewportHeight-link.ActualHeight));
                offset=DeskScroll.VerticalOffset+link.TranslatePoint(new Point(),DeskScroll).Y-top;
            }
            DeskScroll.ScrollToVerticalOffset(offset);
            if(origin.PactRowY.HasValue && SelectedDeskRow() is FrameworkElement row &&
                RowViewport(row,StrategyRows) is ScrollViewer viewport)
            {
                double top=origin.PactRowY.Value;
                // Keep partially visible sources in place unless a resize would hide the entire row.
                if(top<=-row.ActualHeight || top>=viewport.ViewportHeight) top=0;
                viewport.ScrollToVerticalOffset(viewport.VerticalOffset+row.TranslatePoint(new Point(),StrategyRows).Y-top);
            }
        }

        NodeWindow NodeLife(QuestState story,Road node)=>
            plan.Life(story,node,FutureView(story)?plan.AddedLap:plan.First);

        void ShowLife(Road node,NodeWindow life)
        {
            LifeDue.Text=life.Due;
            LifeStart.Text=life.Start;
            LifeAfter.Text=life.After;
            LifeAfter.Foreground=Ink.Brush(life.Closed || node.Life.Post=="no"?"#FFB39F":
                node.Life.Post=="check" || node.Life.Post=="if"?"#F1D19B":"#A8D9C2");
            LifeRecovery.Text=life.Recovery;
            LifePanel.Visibility=Visibility.Visible;
        }

        void DescribeSelection()
        {
            deskLinks.Clear();detailSections.Clear();
            DeskScroll.ScrollToTop();
            LifePanel.Visibility=Visibility.Collapsed;
            NextLinks.Children.Clear();
            LinkedActions.Children.Clear();
            PriorStep.Visibility=VisibleIf(page==1 && trail.Count>0);
            ConfirmQuest.Visibility=QuestOpen.Visibility=AppendQuest.Visibility=Timeline.Visibility=Visibility.Collapsed;
            Timeline.Children.Clear();
            var line=Picked;
            TaskHeadline.Visibility=OpenStory.Visibility=VisibleIf(line?.Story!=null);
            ReadingPane.Visibility=VisibleIf(line!=null);
            Rest.Visibility=VisibleIf(line==null);
            if(line==null)
            {
                if(page==1 && plan.EmptyTracking && Position.Scope==0)
                {
                    RestTitle.Text="指定追踪";
                    RestTip.Text=plan.NeedsPeace?plan.ShadeRecovery:"在收集图鉴中选择道具，点击「加入追踪」。";
                    return;
                }
                RestTitle.Text=page==1?(Position.Scope==3?"出发前":"下一步"):pageLabels[page];
                RestTip.Text=Position.Query!=""||Position.Area!=""?"清空搜索或选择全部区域，查看其他目标。":page==1?(Position.Scope==3?"结局后先留在原世界，核对未用的首领灵魂、支线回报与易漏道具。确认后再从祭祀场营火进入下一轮。":
                    plan.Steps.Any(x=>x.Lap>plan.First)?LaterGoals():
                    "可更换规划目标，或从图鉴加入指定追踪。"):"切换分组或清空搜索即可继续查看。";
                return;
            }
            LineName.Text=line.Title;
            PlaceTag.Foreground=line.Trophy==null?(Brush)Resources["Gold"]:Ink.Brush(line.Tone);
            Say(Condition,"");Say(Deadline,"");Say(PointersHead,"");
            Pointers.Children.Clear();
            CheckOff.Visibility=Delay.Visibility=Correction.Visibility=MissingOnly.Visibility=Visibility.Collapsed;
            CheckOff.IsEnabled=true;
            CheckOff.ToolTip=Delay.ToolTip=null;
            ShowItem.Visibility=VisibleIf(line.Item!=null);
            RemovePin.Visibility=VisibleIf(page==1 && line.Item!=null && hero.Tracked.Contains(line.Item.Id));
            var offer=line.Item==null?null:Offering.For(line.Item.Id);
            ToSword.Tag=offer?.Key;
            ToSword.Visibility=VisibleIf(offer!=null && offer.Key!="spear");
            ToSword.IsEnabled=Current!=null && !sending;
            ToSword.ToolTip=Current==null?"先检测存档，再带入库存预览":"带入当前角色的库存预览，目标与数量可修改";
            if(line.Story!=null) DescribeQuest(line.Story);
            else if(line.Step!=null) DescribeRoute(line.Step);
            else if(line.Trophy!=null) DescribeTrophy(line.Trophy);
            else if(line.Stock!=null) DescribePact(line.Stock);
            else
            {
                PlaceTag.Text=missingTrophy.Title;
                Say(LineLocation,line.Item.Zone+"   ·   "+line.Item.Journey);
                Instruction.Text=line.Item.Guide;
                Say(Deadline,line.Item.Caution);
                MissingOnly.Content="返回成就";
                MissingOnly.Visibility=Visibility.Visible;
            }
        }

        bool CanRecord(Step step)
        {
            if(step.Item!=null || step.Done || step.Deferred || Position.Scope==6) return true;
            var owners=plan.Stories.Where(q=>q.ThisRound && q.Focus.Any(n=>n.Id==step.Key)).ToList();
            return owners.Count==0 || owners.Any(q=>q.CanConfirm(itinerary.Roads[step.Key]));
        }
        void DescribeRoute(Step r)
        {
            string kind=RouteKind(r);
            PlaceTag.Text=(r.Done && r.Item!=null?"收集记录":RoundTitle(r.Lap))+"   ·   "+kind+(r.Item?.Achievement==true?"   ·   ◆":"");
            if(kind=="可选支线" || kind=="必做支线") PlaceTag.Foreground=Ink.Brush(PriorityColor(kind));
            Say(LineLocation,r.Item!=null&&r.StageFire==""&&r.Zone!=r.Where?r.Zone+"   ·   "+r.Where:r.Location);
            Say(Condition,r.Reason);
            Instruction.Text=r.Action;
            string caution=r.Warning;
            if(r.Item==null && itinerary.Roads.TryGetValue(r.Key,out var node) && node.Life!=null)
            {
                ShowLife(node,plan.Life(null,node,r.Lap));
                // The panel gives the effective route deadline once. Keep the other warnings.
                if(r.DisplayLimit.Kind!=LimitKind.None) caution=caution.Replace(r.DisplayLimit.Label+"。","");
            }
            if(r.Item!=null && r.DisplayLimit.Kind!=LimitKind.None)
                caution="前置步骤 · "+r.DisplayLimit.Label+"。"+caution;
            Say(Deadline,caution);
            if(r.Key=="exchange") NestList(r.Lap);
            LinkToStories(r);
            if(HasReminders(r)) AddReminder(r);
            if(Position.Scope==3 && r.Lap==plan.First)
            {
                var finish=ActionLink("◇  换周目前核对支线  →",true);
                finish.Click+=(o,e)=>{ positions[4]=new Bookmark{Section="finish",ListMode=true};Navigate(4); };
                NextLinks.Children.Add(finish);
            }
            if(!r.Done&&!r.Deferred) ShowPredecessors(r);
            bool current=r.Lap==plan.First;
            if(r.Done || r.Deferred)
            {
                CheckOff.Content=r.Deferred?"取消延后":"撤销标记";
                CheckOff.Visibility=VisibleIf(r.Manual);
            }
            else if(current)
            {
                bool material=r.Item!=null && plan.Has(r.Item.Id);
                CheckOff.Visibility=VisibleIf(!material && CanRecord(r));
                CheckOff.Content=(r.Key=="pledge" || r.Key=="pledge30")?"本轮已贡献":r.Item==null?"标记完成":"标记收过";
                if(r.Key=="exchange") CheckOff.Content="已核对清单";
                CheckOff.ToolTip=(r.Key=="pledge" || r.Key=="pledge30")?"仅确认本轮实际贡献并达到目标。已经领过的奖励请单独标记收过。":"仅修改本地规划，可从「已完成」撤销";
                Delay.Visibility=VisibleIf(Position.Scope!=6);
                Delay.Content="延至下轮";
                Delay.ToolTip="关联目标也会重排，可从「已延后」撤销";
                if(material) Say(Condition,"重新持有原料后再检测库存，历史记录不能用于合成。");
            }
            else if(r.Blocker!="")
            {
                Correction.Visibility=Visibility.Visible;
                Correction.ToolTip=itinerary.Roads[r.Blocker].Title;
            }
            if(Position.Scope==3)
            {
                Say(PointersHead,"进入下一轮前");
                Pointers.Children.Add(new TextBlock{Text="先留在本轮，核对结局、支线奖励和未用的首领灵魂。准备好再从祭祀场营火出发。",
                    TextWrapping=TextWrapping.Wrap,Foreground=Ink.Brush("#CFC4B2")});
            }
            else if(r.Item!=null)
            {
                var drop=itinerary.Drops[r.Item.Id];
                if(itinerary.NestRewards.TryGetValue(r.Item.Id,out var trade) || r.Item.Id==NestTrade.Call)
                {
                    trade=trade??plan.CallTrade(r);
                    Say(PointersHead,"鸟巢交换材料");
                    Link(Pointers,null,byId[(plan.NestMaterial(trade,r.Lap)??trade.Inputs[0]).Id]);
                }
                else if(drop.Soul!=0)
                {
                    Say(PointersHead,"炼成消耗");
                    Link(Pointers,null,byId[drop.Soul]);
                    foreach(var alt in itinerary.Drops.Values.Where(d=>d.Soul==drop.Soul && d.Item.Id!=r.Item.Id))
                        Link(Pointers,null,byId[alt.Item.Id],"也可炼成   ");
                }
                else if(Offering.For(r.Item.Id) is Offering offer)
                {
                    Say(PointersHead,"誓约材料");
                    Link(Pointers,null,byId[offer.Material]);
                }
            }
        }

        string LaterGoals()
        {
            var next=plan.Steps.Where(s=>s.Lap>plan.First && s.Main).OrderBy(s=>s.Lap).FirstOrDefault();
            if(next==null) return "切换到后续周目，查看剩余安排。";
            return RoundTitle(next.Lap)+"   ·   "+next.Title+(next.Reason==""?"":"\n"+next.Reason);
        }
        void ShowPredecessors(Step step)
        {
            foreach(string id in step.Predecessors)
            {
                var previous=plan.Steps.FirstOrDefault(x=>x.Lap==step.Lap && x.Key==id);
                if(previous==null || hero.Compact && previous.Transit && !previous.Main) continue;
                if(NextLinks.Children.Count==0) NextLinks.Children.Add(new TextBlock{Style=(Style)FindResource("Eyebrow"),
                    Text="先完成",Margin=new Thickness(0,10,0,4)});
                var b=new Button{Style=(Style)FindResource("Flat"),HorizontalContentAlignment=HorizontalAlignment.Left,
                    Padding=new Thickness(1,3,2,3),Foreground=Ink.Brush("#E2D0B8"),ToolTip=previous.Where,
                    Content=new TextBlock{Text="→  "+previous.Title,TextWrapping=TextWrapping.Wrap}};
                System.Windows.Automation.AutomationProperties.SetName(b,previous.Title);
                b.Click+=(sender,e)=>GoToStep(previous.Lap,previous.Identifier,0);
                NextLinks.Children.Add(b);
            }
        }
        void GoToStep(int lap,string identifier,int scope)
        {
            trail.Push(Position);
            positions[1]=new Bookmark{Scope=scope,Section=lap.ToString(),Selection=identifier};
            UpdateDesk();
        }
        void PreviousStep(object s,RoutedEventArgs e)
        {
            if(page!=1 || trail.Count==0) return;
            positions[1]=trail.Pop();
            UpdateDesk();
        }
        void DescribeTrophy(Trophy t)
        {
            PlaceTag.Text=t.Group+" · "+(Picked.Locked||Picked.Unlocked?"Steam 本地":"")+Picked.Tag;
            Say(LineLocation,plan.Evidence(t));
            Instruction.Text=t.Detail;
            CheckOff.Visibility=VisibleIf(!plan.Automatic(t));
            CheckOff.Content=plan.Confirmed(t)?"撤销确认":"已在 Steam 解锁";
            bool allowed=t.Id!="all"||plan.Confirmed(t)||itinerary.Trophies.Where(x=>x.Id!="all").All(plan.Confirmed);
            CheckOff.IsEnabled=Current!=null && allowed;
            if(!allowed) Say(Condition,"先确认其余 42 项，再核对总成就。");
            int left=t.Items.Length-plan.Count(t);
            if(left>0)
            {
                MissingOnly.Content="查看缺失   "+left;
                MissingOnly.Visibility=Visibility.Visible;
                Say(PointersHead,left>4?"待收集   ·   前 4 项":"待收集");
                foreach(int id in t.Items.Where(id=>!plan.Has(id)).Take(4)) Link(Pointers,null,byId[id]);
            }
            if(t.Items.Length>0 && Current!=null)
            {
                int held=t.Items.Count(id=>byId[id].Status==State.Held);
                if(held<plan.Count(t)) Say(Deadline,"当前持有 "+held+" 项。此前收过的物品也计入规划，请以 Steam 为准。");
            }
        }
        void ShowSupplyCounts(Stock row)
        {
            string separator=DeskSide.Width.Value<300?"\n":"   ·   ";
            Say(LineLocation,Current==null?"尚未检测":row.Bag.HasValue?
                "背包 "+row.Bag+"   ·   仓库 "+row.Box+separator+"合计 "+(row.Bag+row.Box):"库存待核对");
        }
        void DescribePact(Stock row)
        {
            var o=row.Offer;
            PlaceTag.Text=byId[o.Pact].Item.Name;
            ShowSupplyCounts(row);
            Instruction.Text=row.Item.Guide;
            if(Current!=null && row.TotalRequired>0)
            {
                if(row.Needed==null) Say(Condition,"尚有成就奖励待核对。");
                else if(row.Needed==0) Say(Condition,"成就奖励已持有。");
                else if(row.Bag.HasValue)
                {
                    int gap=Math.Max(0,row.Needed.Value-row.Bag.Value-row.Box.Value);
                    Say(Condition,"成就奖励需累计献上 "+row.Needed+" 个。"+(gap==0?"当前库存已足够。":"若尚未献过，还差 "+gap+" 个。"));
                }
            }
            if(o.Key=="tongue") Say(Deadline,"用于升阶会影响希里丝支线，优先核对本轮选择。");
            Say(PointersHead,"累计献上");
            Link(Pointers,null,byId[o.First],"10   ");
            foreach(int id in o.Last) Link(Pointers,null,byId[id],"30   ");
        }
        void TrophyItems(object s,RoutedEventArgs e)
        {
            if(Position.Scope==3) { ReturnToTrophy();return; }
            missingTrophy=Picked?.Trophy;
            if(missingTrophy==null || missingTrophy.Items.Length==0) return;
            Position.Selection=Position.Query="";
            Position.Scope=3;UpdateDesk();
        }
        void ReturnToTrophy()
        {
            Position.Selection=missingTrophy?.Id??"";
            Position.Scope=0;
            missingTrophy=null;
            Position.Query="";
            UpdateDesk();
        }
        void BatchTrophies(object s,RoutedEventArgs e)
        {
            if(page!=2 || Current==null || Position.Scope==3) return;
            RenderRows();
            bool add=Position.Scope!=2;
            var rows=StrategyRows.Items.Cast<DeskLine>().Select(x=>x.Trophy)
                .Where(t=>!plan.Automatic(t) && (t.Id!="all"||!add) && plan.Confirmed(t)!=add).ToArray();
            if(rows.Length==0) { SetMessage("没有可批量更改的成就。总成就需单独确认。");return; }
            string text=(add?"确认筛选内 "+rows.Length+" 项均已在 Steam 解锁？\n总成就需单独核对。":
                "撤销筛选内 "+rows.Length+" 项及总成就的确认？")+"\n仅修改本机记录，同一存档路径的角色共享。";
            if(MessageBox.Show(this,text,"核对成就",MessageBoxButton.YesNo,MessageBoxImage.Question,
               MessageBoxResult.No)!=MessageBoxResult.Yes) return;
            foreach(var t in rows) HeroPlan.Set(book.Account.Unlocked,t.Id,add);
            if(!add) book.Account.Unlocked.Remove("all");
            SavePlan();
        }
        void MoveToNext()
        {
            var rows=StrategyRows.Items.Cast<DeskLine>().ToList();
            int index=StrategyRows.SelectedIndex;
            Position.Selection=index+1<rows.Count?rows[index+1].Key:index>0?rows[index-1].Key:"";
        }
        void ApplyStep(object s,RoutedEventArgs e)
        {
            var t=Picked?.Trophy;
            if(t!=null)
            {
                if(Current==null || plan.Automatic(t)) return;
                bool was=plan.Confirmed(t);
                if(!was && t.Id=="all" && itinerary.Trophies.Any(x=>x.Id!="all"&&!plan.Confirmed(x))) return;
                HeroPlan.Set(book.Account.Unlocked,t.Id,!was);
                if(was) book.Account.Unlocked.Remove("all");
                if(Position.Scope!=0) MoveToNext();
                SavePlan();return;
            }
            var step=Picked?.Step;
            if(step==null || step.Lap!=plan.First || !CanRecord(step)) return;
            if(step.Key=="paleShop" && !step.Deferred) { CheckShop(step.Done);return; }
            if(step.Done || step.Deferred)
            {
                if(!step.Manual) return;
                if(step.Deferred) hero.Deferred.Remove(step.Key);
                else if(step.Item!=null) hero.Manual.Remove(step.Item.Id);
                else hero.Completed.Remove(step.Key);
            }
            else
            {
                if(step.Item==null)
                {
                    if(Itinerary.Finals.Contains(step.Key)) hero.Completed.RemoveAll(Itinerary.Finals.Contains);
                    hero.Completed.Add(step.Key);
                }
                else HeroPlan.Set(hero.Manual,step.Item.Id,true);
                hero.Deferred.Remove(step.Key);
            }
            plan.RecordOuting(step.Key,hero.Completed.Contains(step.Key));
            if(Position.Scope!=6) MoveToNext();
            SavePlan();
        }
        void SkipStep(object s,RoutedEventArgs e)
        {
            var r=Picked?.Step;
            if(r==null || r.Done || r.Deferred || r.Lap!=plan.First) return;
            HeroPlan.Set(hero.Deferred,r.Key,true);
            MoveToNext();
            SavePlan();
        }
        void InspectBlocker(object s,RoutedEventArgs e)
        {
            string key=Picked?.Step?.Blocker;
            if(String.IsNullOrEmpty(key)) return;
            GoToStep(plan.First,key+"@"+plan.First,6);
        }
    }
}
