using System;
using System.Linq;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        string edition="游戏本体",returnEdition;
        int returnStage=-1;
        static string EditionOf(QuestState story,Road n)=>QuestCalendar.EditionOf(story,n);
        CalendarBand selectedBand;
        string linkedStep;
        int stage=-1;
        bool narrowGuide,shortGuide,changingGuide;
        bool CalendarVisible=>InQuests&&!Position.ListMode;
        int Columns=>QuestCalendar.Stages[edition].Length;
        static readonly string[] GuideFilters={"本轮待办","全部支线","已入规划","必做支线","可选支线","即将错过","待核对","我的追踪","路线取舍","手动延后","已追加周目","本轮已中断","奖励已齐","已完成"};
        static readonly string[] FilterKeys={"","*","planned","must","optional","urgent","review","pin","spare","delayed","added","interrupted","paid","done"};

        void ResetCalendar()
        {
            guideReturn=null;
            changingGuide=true;
            edition="游戏本体";stage=-1;selectedBand=null;linkedStep=null;
            GuideScroll.ScrollToLeftEnd();
            GuideSearch.Clear();
            GuideScope.ItemsSource=GuideFilters;
            GuideScope.SelectedIndex=Current==null?1:0;
            GuideScroll.ScrollToTop();
            changingGuide=false;
        }
        void ShowCalendar(object sender,RoutedEventArgs e)
        {
            if(InQuests && Position.ListMode && (sender==GuideReturn || sender==QuestTab))
            {
                int filter=Array.IndexOf(FilterKeys,Position.Section);
                changingGuide=true;
                if(filter>=0)
                {
                    GuideScope.SelectedIndex=filter;
                    GuideSearch.Text=Position.Query;
                    if(Picked?.Story!=null && (scale==null || !Picked.Story.FullChain.Any(n=>scale.Place(n)>=0)))
                    { edition=EditionOf(Picked.Story,FirstInList(Picked.Story));stage=-1; }
                }
                else if(QuestCalendar.Stages.ContainsKey(Position.Section))
                {
                    edition=Position.Section;stage=-1;GuideScope.SelectedIndex=1;
                    GuideSearch.Text=Position.Query;
                }
                changingGuide=false;
            }
            guideReturn=null;
            selectedBand=null;linkedStep=null;
            positions[4]=new Bookmark{Section="*"};
            Navigate(4);
            if(Current!=null && GuideSearch.Text.Trim()=="" && stage<0)
                Reveal(plan.Progress.Column(edition));
        }
        void ViewPlannedQuests(object sender,RoutedEventArgs e)
        {
            changingGuide=true;
            stage=-1;GuideSearch.Clear();
            GuideScope.SelectedIndex=Array.IndexOf(FilterKeys,"planned");
            var editions=plan.Stories.Where(s=>MatchQuest(s,"planned"))
                .SelectMany(s=>FilterSteps(s,"planned").Select(n=>EditionOf(s,n))).Distinct().ToArray();
            if(!editions.Contains(edition)) edition=editions.FirstOrDefault()??"游戏本体";
            changingGuide=false;
            GuideScroll.ScrollToTop();
            ShowCalendar(null,null);
        }
        void UseQuestList(object sender,RoutedEventArgs e)
        {
            selectedBand=null;
            positions[4]=new Bookmark{ListMode=true,Section=FilterKeys[GuideScope.SelectedIndex],Query=GuideSearch.Text};
            UpdateDesk();
        }
        void OpenBand(QuestState story,CalendarBand band,string fromStep=null,CalendarFocus focus=CalendarFocus.Fire)
        {
            var chosen=LinkedNode(story,band,fromStep);
            string destination=EditionOf(story,chosen??story.Next);
            if(selectedBand==null || !CalendarVisible)
            {
                returnLocation=location;returnVertical=GuideScroll.VerticalOffset;
                returnEdition=CalendarVisible?edition:destination;
                returnStage=CalendarVisible?stage:-1;
            }
            if(edition!=destination)
            {
                edition=destination;stage=-1;
                // Only an explicit cross-edition link changes maps during inspection.
                focus=CalendarFocus.Fire;
            }
            linkedStep=fromStep;
            calendarFocus=focus;
            selectedBand=band;
            double before=GuideScroll.HorizontalOffset;
            positions[4]=new Bookmark{Section="*",Selection=story.Story.Id};
            if(InQuests) UpdateDesk(); else Navigate(4);
            GuideClose.Focus();
            var node=SelectedNode(story);
            FocusLimit(story,node);
            if(focus==CalendarFocus.Inspect)
            {
                // A story card can be several maps away from its actual location.
                // Preserve even the padded ends of the ruler while showing its details.
                GuideScroll.ScrollToHorizontalOffset(before);
                return;
            }
            if(summaries.TryGetValue(story,out var label))
            {
                GuideScroll.UpdateLayout();
                double y=label.TranslatePoint(new Point(),GuideRows).Y;
                double bottom=y+((Grid)label.Parent).ActualHeight-GuideScroll.ViewportHeight;
                if(y<GuideScroll.VerticalOffset) GuideScroll.ScrollToVerticalOffset(y);
                else if(bottom>GuideScroll.VerticalOffset) GuideScroll.ScrollToVerticalOffset(bottom);
            }
        }
        void CloseCalendarDetail(object sender,RoutedEventArgs e)
        {
            bool restore=selectedBand!=null && (sender==GuideClose || sender==null);
            bool crossed=selectedBand!=null && returnEdition!=null && returnEdition!=edition;
            selectedBand=null;linkedStep=null;Desk.Visibility=Visibility.Collapsed;
            if(guideReturn!=null && restore) { RestoreGuide();return; }
            guideReturn=null;
            if(crossed)
            {
                if(restore) { edition=returnEdition;stage=returnStage; }
                RenderCalendar();
            }
            ClearFocus();
            DrawProgress(Current==null?-1:plan.Progress.Column(edition));
            if(restore) { GuideScroll.ScrollToHorizontalOffset(scale.Pixels(returnLocation));GuideScroll.ScrollToVerticalOffset(returnVertical); }
            PositionLabels(GuideScroll.HorizontalOffset);
            GuideScroll.Focus();
        }
        void ChangeEdition(object sender,RoutedEventArgs e)
        {
            edition=(string)((Button)sender).Tag;
            GuideScroll.ScrollToLeftEnd();
            stage=-1;
            FilterCalendar(sender,e);
            if(Current!=null && GuideSearch.Text.Trim()=="") Reveal(plan.Progress.Column(edition));
        }
        void FilterCalendar(object sender,RoutedEventArgs e)
        {
            if(changingGuide||!CalendarVisible||plan==null||GuideScope.SelectedIndex<0) return;
            guideReturn=null;
            if(selectedBand!=null) { selectedBand=null;Desk.Visibility=Visibility.Collapsed; }
            GuideScroll.ScrollToTop();
            RenderCalendar();
        }
        void FitCalendar(object sender,SizeChangedEventArgs e)
        {
            bool compact=e.NewSize.Width<980,low=e.NewSize.Height<405;
            if(compact==narrowGuide && low==shortGuide && !e.WidthChanged) return;
            narrowGuide=compact;shortGuide=low;
            if(CalendarVisible && plan!=null) RenderCalendar();
        }
        void CalendarKeys(KeyEventArgs e)
        {
            if(e.Key==Key.F && Keyboard.Modifiers==ModifierKeys.Control)
            { CloseCalendarDetail(null,null);GuideSearch.Focus();GuideSearch.SelectAll(); }
            else if(e.Key==Key.Escape && !GuideScope.IsDropDownOpen)
            {
                if(selectedBand!=null) CloseCalendarDetail(null,null);
                else if(GuideSearch.Text!="") GuideSearch.Clear();
                else if(stage>=0) { stage=-1;FilterCalendar(null,null); }
                else return;
            }
            else if(e.Key==Key.Enter && GuideSearch.IsKeyboardFocused)
            {
                var first=GuideRows.Children.OfType<Grid>().Select(g=>g.Tag as QuestState).Where(s=>s!=null).Select(s=>summaries[s]).FirstOrDefault();
                if(first!=null) first.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            }
            else return;
            e.Handled=true;
        }

        string StoryTerms(QuestState s)
        {
            var q=s.Story;
            if(Scoped(s))
            {
                var work=QuestFilter=="must"?s.RequiredSteps:s.Focus;
                return Item.Normalize(WorkTitle(s)+q.Id+s.Status+
                    string.Join("",work.Select(n=>plan.Location(n)+plan.Stage(n)+n.Title))+
                    string.Join("",work.SelectMany(plan.GoalNames)));
            }
            return Item.Normalize(q.Title+q.Id+q.Guide+q.Caution+s.Status+
                string.Join("",s.FullChain.Select(r=>plan.Location(r)+plan.Stage(r)+r.Title))+
                string.Join("",Bands(s).Select(b=>b.Title))+
                string.Join("",q.Rewards.Select(i=>catalog.ById[i].DisplayName)));
        }
        bool VisibleStory(QuestState s)
        {
            string key=FilterKeys[GuideScope.SelectedIndex];
            if(!MatchQuest(s,key)) return false;
            // A deliberate jump to a completed step may cross editions.
            bool history=selectedBand!=null && Position.Selection==s.Story.Id && edition!=returnEdition;
            var steps=history?s.FullChain:FilterSteps(s,key);
            if(!steps.Any(n=>scale.Place(n)>=0)) return false;
            if(stage>=0 && !steps.Any(n=>InRegion(scale.Place(n)) || InRegion(scale.Stage(n)) ||
                n.AlternateFire!="" && InRegion(scale.Locate(n.AlternateFire,-1)) || InRegion(scale.Deadline(plan.Marker(s,n))))) return false;
            bool InRegion(double value)=>value>=0 && scale.Region(value)==stage;
            if(string.IsNullOrWhiteSpace(GuideSearch.Text)) return true;
            var words=StoryTerms(s);
            return GuideSearch.Text.Split((char[])null,StringSplitOptions.RemoveEmptyEntries)
                .All(t=>words.Contains(Item.Normalize(t).Replace("黑色印记","黑暗印记").Replace("敌对白色影子","白色影子")));
        }
        CalendarBand[] Bands(QuestState s)=>itinerary.Calendar.For(s.Story.Id,s.FullChain);
        string Family(QuestState s)
        {
            if(Current!=null)
            {
                if(s.Complete) return "已完成";
                if(s.Spare) return s.HoldGroup;
                if(s.Settled) return "奖励已齐";
                if(s.Urgent && FilterKeys[GuideScope.SelectedIndex]!="review") return "即将错过";
                if(s.NeedsCheck) return "待核对";
                if(!s.ThisRound) return "未排入本轮";
                return s.Required?"必做支线":"可选支线";
            }
            int id=int.Parse(s.Story.Id.Substring(1));
            if(id>24) return edition;
            if(id<=5||id==23) return "人物与结局";
            if(id>=13&&id<=20) return "召唤与入侵";
            return "旅途中相遇";
        }
        static readonly string[] FamilyOrder={"即将错过","待核对","必做支线","可选支线","未排入本轮","路线取舍","手动延后","已追加周目","本轮已中断","奖励已齐","已完成",
            "人物与结局","召唤与入侵","旅途中相遇","绘画世界","环印城"};
        void RenderCalendar()
        {
            if(GuideScope.SelectedIndex<0) return;
            GuideHint.Visibility=VisibleIf(GuideSearch.Text=="");
            GuideHint.Text=narrowGuide?"搜索支线":"搜索人物、地点或奖励";
            GuideScope.Width=narrowGuide?110:132;
            foreach(Button b in GuideEditions.Children)
            {
                bool active=(string)b.Tag==edition;
                b.Padding=new Thickness(narrowGuide?8:15,5,narrowGuide?8:15,5);
                b.Background=(Brush)Resources[active?"PageSelected":"PageRail"];
                b.Foreground=Ink.Brush(active?"#FFD195":"#D7CCBC");
                b.BorderBrush=Ink.Brush(active?"#EC984F":"#4B433A");
            }
            PrepareScale();
            summaries.Clear();
            var visible=plan.Stories.Where(VisibleStory).ToList();
            string query=Item.Normalize(GuideSearch.Text);
            if(query!="")
            {
                var exact=visible.Where(s=>Item.Normalize(s.Story.Title)==query ||
                    s.Story.Rewards.Any(id=>Item.Normalize(catalog.ById[id].Name)==query ||
                        Item.Normalize(catalog.ById[id].DisplayName)==query)).ToList();
                if(exact.Count>0) visible=exact;
            }
            int highlight=Current==null?-1:plan.Progress.Column(edition);
            DrawProgress(highlight);
            DrawAxis(visible.Count,highlight);
            RefreshGuide();
            PaintScale(location);
            GuideRows.Children.Clear();
            var groups=visible.GroupBy(Family).OrderBy(g=>Array.IndexOf(FamilyOrder,g.Key));
            foreach(var group in groups)
            {
                GuideRows.Children.Add(GroupHeading(group.Key,group.Count()));
                foreach(var s in group.OrderByDescending(s=>s.Urgent).ThenByDescending(s=>s.Review)
                    .ThenByDescending(s=>s.Required).ThenByDescending(s=>s.Now).ThenByDescending(s=>s.Tracked).ThenByDescending(s=>s.NextRequired)
                    .ThenBy(s=>s.Story.Id))
                    GuideRows.Children.Add(CalendarRow(s));
            }
            GuideScroll.ScrollToHorizontalOffset(scale.Pixels(location));
            var selected=selectedBand==null?null:plan.Stories.FirstOrDefault(s=>s.Story.Id==Position.Selection);
            if(selected!=null && !visible.Contains(selected))
            {
                selectedBand=null;linkedStep=null;Desk.Visibility=Visibility.Collapsed;
                ClearFocus();
            }
            else if(selected!=null) FocusLimit(selected,SelectedNode(selected));
            if(query!="" && visible.Count==1 && selectedBand==null && stage<0)
            {
                var s=visible[0];
                var local=DisplayChain(s).Where(n=>scale.Place(n)>=0).ToArray();
                Seek(scale.Units(scale.StoryCenters(local)[Array.IndexOf(local,LocalStep(s))]));
            }
            GuideEmpty.Visibility=VisibleIf(visible.Count==0);
            GuideEmpty.Text=GuideSearch.Text.Trim()!=""?(GuideScope.SelectedIndex==1?"当前篇章没有匹配的支线":"当前筛选无结果，可切换到「全部支线」"):
                FilterKeys[GuideScope.SelectedIndex]=="planned"?"所选范围内暂无已安排支线":
                Current==null?"检测存档后查看本轮状态，选择「全部支线」可预览日历":
                stage>=0?"本地区暂无匹配支线，点击「全部地区」取消筛选":"暂无匹配任务，可切换到「全部支线」";
        }

        void GuideOptions(object sender,RoutedEventArgs e)
        {
            Navigate(1);
            ShowChoices(null,null);
        }
        void LocateCurrent(object sender,RoutedEventArgs e)
        {
            changingGuide=true;
            stage=-1;
            GuideSearch.Clear();GuideScope.SelectedIndex=0;
            changingGuide=false;
            FilterCalendar(sender,e);
            Reveal(plan.Progress.Column(edition));
        }

        double RailSize=>narrowGuide?198:264;
        void DrawProgress(int current)
        {
            string[] names=QuestCalendar.Stages[edition];
            bool pinned=plan.Stories.Any(s=>s.Tracked && s.ThisRound && !s.Required);
            string scope=plan.FullCollection?DlcBox.Items[hero.Dlc].ToString():plan.EmptyTracking?"暂无目标":
                plan.IncludeExtras?"顺路拿奖励":pinned?"必要支线和追踪":"只做必要支线";
            GuidePlan.Content=(hero.Goal==0?"全成就":plan.FullCollection?"全收集":"指定追踪")+" · "+scope+"  ↗";
            GuidePlan.ToolTip=GuidePlan.Content+"\n本轮待办随周目规划更新，另保留已追踪的兼容支线。";
            GuideProgress.FontSize=narrowGuide?13:15;
            GuideProgress.Text=Current==null?"路线预览   ·   检测后显示本轮进度":
                RoundTitle(plan.First)+"   /   "+(current<0?edition+"进度待核对":
                (narrowGuide?"":"当前地区   ")+names[current]+"   ·   已确认 "+plan.Progress.Latest(edition));
            GuideProgress.ToolTip=GuideProgress.Text+"\n按推荐路线显示本轮已确认的最远节点，不代表实时位置或此前步骤全部完成。";
            LocateStage.Visibility=VisibleIf(current>=0);
            string key=FilterKeys[GuideScope.SelectedIndex];
            bool follows=Current!=null && (key=="" || key=="urgent" || key=="review" || key=="planned");
            if(!follows) GuidePlan.ToolTip=Current==null?"周目规划选项 · 检测存档后显示本轮待办":"打开周目规划选项";
            GuidePlan.Content=narrowGuide?"规划 ↗":follows?GuidePlan.Content:"规划选项  ↗";
        }
        void SetColumns(Grid grid)
        {
            grid.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(RailSize+lead)});
            for(int i=0;i<Columns;i++) grid.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(scale.Edges[i+1]-scale.Edges[i])});
            grid.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(tail)});
        }
        static TextBlock Caption(string value,string color,double size,bool bold=false)
        {
            return new TextBlock{Text=value,FontSize=size,Foreground=Ink.Brush(color),TextTrimming=TextTrimming.CharacterEllipsis,
                FontWeight=bold?FontWeights.SemiBold:FontWeights.Normal,VerticalAlignment=VerticalAlignment.Center};
        }
        Button Cell(string name,Brush background,string edge)
        {
            var b=new Button{Style=(Style)FindResource("CalendarCell"),Background=background,
                BorderBrush=Ink.Brush(edge),BorderThickness=new Thickness(1),MinHeight=0};
            AutomationProperties.SetName(b,name);return b;
        }
        void DrawAxis(int count,int highlight)
        {
            GuideAxis.Children.Clear();GuideAxis.ColumnDefinitions.Clear();
            SetColumns(GuideAxis);
            GuideAxis.Height=shortGuide?42:55;
            ScaleTip.Margin=new Thickness(RailSize+lead-6,GuideAxis.Height+40,0,0);
            for(int i=-1;i<Columns;i++)
            {
                int col=i;
                bool active=i>=0 && i==highlight;
                string title=i<0?"支线日历":QuestCalendar.Stages[edition][i];
                var fires=i<0?null:plan.Progress.Points(edition,i);
                string sub=i<0?(stage>=0?"清除地区筛选":count+" 条支线"):
                    (Current==null?"":fires.Count(plan.Progress.Lit)+" / ")+fires.Length+" 处营火";
                bool filtered=i>=0 && i==stage;
                var b=Cell(title,(Brush)Resources[active?"PageSelected":filtered?"PageHover":"PageDetail"],active?"#FFAF62":filtered?"#E1C699":"#464853");
                b.BorderThickness=new Thickness(i<0?0:1,0,0,active||filtered?3:0);
                b.ToolTip=i<0?"显示全部地区":title+"  ·  点击定位，拖动浏览";
                var stack=new StackPanel{VerticalAlignment=VerticalAlignment.Center};
                var head=Caption(title,i<0?pageColors[page].accent:active?"#FFC085":"#F6E4C7",narrowGuide?14:16,true);
                head.HorizontalAlignment=HorizontalAlignment.Center;stack.Children.Add(head);
                if(active) sub="◆ 当前"+(filtered?" · 筛选中":"");
                else if(filtered) sub="筛选中";
                var note=Caption(sub,active?"#FFDAA8":"#BDB4A9",narrowGuide?11:12);
                note.HorizontalAlignment=HorizontalAlignment.Center;stack.Children.Add(note);
                if(i>=0) { stack.HorizontalAlignment=HorizontalAlignment.Center;stack.RenderTransform=new TranslateTransform(); }
                b.Content=stack;
                b.Click+=(o,e)=>{
                    if(col<0) { stage=-1;FilterCalendar(null,null); }
                    else Reveal(col);
                };
                if(i<0) { b.Width=RailSize;b.HorizontalAlignment=HorizontalAlignment.Left;b.RenderTransform=frozenAxis;Panel.SetZIndex(b,1); }
                Grid.SetColumn(b,i+1);GuideAxis.Children.Add(b);
            }
        }
        FrameworkElement GroupHeading(string label,int count)
        {
            var line=new DockPanel{Height=shortGuide?24:29,Margin=new Thickness(11,0,10,0)};
            bool hot=label=="即将错过";
            var color=PriorityColor(label);
            var badge=new Border{CornerRadius=new CornerRadius(12),BorderBrush=Ink.Brush(hot?"#C36B43":"#8F7759"),
                BorderThickness=new Thickness(1),Padding=new Thickness(13,1,13,2),VerticalAlignment=VerticalAlignment.Center,
                Child=Caption((hot?"⚠  ":"")+label+"     "+count,color,13,true)};
            line.RenderTransform=frozenRail;
            line.Children.Add(badge);
            line.Children.Add(new Border{Height=1,Margin=new Thickness(9,0,0,0),Background=Ink.Brush("#574B3B")});
            return line;
        }

        Road SelectedNode(QuestState s)
        {
            if(!CalendarVisible) return FirstInList(s);
            if(selectedBand==null) return s.Next;
            var nodes=selectedBand.Steps(s);
            return LinkedNode(s,selectedBand,linkedStep) ??
                nodes.FirstOrDefault(n=>n==s.Next) ?? nodes.FirstOrDefault(s.Active) ??
                nodes.FirstOrDefault(n=>!plan.Passed(n.Id)) ?? nodes.LastOrDefault() ?? s.Next;
        }
        static string ToneFor(QuestLimit limit)=>limit.Kind==LimitKind.Hard?"#FF967F":
            limit.Kind==LimitKind.None?"#BDB6AC":"#FFD291";
    }
}
