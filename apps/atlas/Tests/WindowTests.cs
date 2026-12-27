using System;
using System.Linq;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Documents;
using System.Windows.Automation;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace EmberAtlas
{
    public partial class ScanWindow
    {
        // No discovery, process queries or preference file reads in layout tests.
        internal static ScanWindow Preview()
        {
            var w=new ScanWindow();
            w.files.Add(@"C:\Sample\DS30000.sl2");
            w.Sources.Items.Add("存档 01   ·   2026/12/12 12:30   ·   DS30000.sl2");
            w.Sources.SelectedIndex=0;
            w.Where.Text="第一次检测，请先选择本机目录";
            return w;
        }
    }
    public partial class AtlasWindow
    {
        internal void FlushSearch() { RefreshList(); }
        internal void SelectAllStories() { Sections.SelectedItem=Sections.Items.Cast<Section>().Single(s=>s.Key=="*"); }
        internal void FlushDesk() { RenderRows(); }
        internal object FirstStatus(string tag)=>StrategyRows.Items.Cast<DeskLine>().First(r=>r.Tag==tag);
        internal void PainterReturn()
        {
            hero.ResetJourney();
            hero.Goal=2;hero.Extras=false;hero.Tracked.Clear();
            hero.PinnedQuests.Add("Q30");hero.Completed.AddRange(new[]{"gael","village"});
            Replan(true);
        }
        internal void TargetStories(params string[] names)
        {
            hero.ResetJourney();
            hero.Extras=false;hero.Goal=2;
            hero.Tracked=names.Select(name=>catalog.Items.Single(i=>i.Name==name).Id).ToList();
            Replan(true);
        }
    }
    internal static partial class Tests
    {
        static void SetUp(Window w)
        {
            w.WindowStartupLocation=WindowStartupLocation.Manual;
            w.Left=-20000; w.Top=-20000;
            w.ShowActivated=false; w.ShowInTaskbar=false;
            w.Show();
        }
        static IEnumerable<Button> FindVisualButtons(DependencyObject root)
        {
            if(root is Button button) yield return button;
            foreach(var child in LogicalTreeHelper.GetChildren(root).OfType<DependencyObject>())
                foreach(var b in FindVisualButtons(child)) yield return b;
        }
        static IEnumerable<T> VisualChildren<T>(DependencyObject root) where T:DependencyObject
        {
            for(int i=0;i<VisualTreeHelper.GetChildrenCount(root);i++)
            {
                var child=VisualTreeHelper.GetChild(root,i);
                if(child is T match) yield return match;
                foreach(var descendant in VisualChildren<T>(child)) yield return descendant;
            }
        }
        static void StockNavigation(string folder)
        {
            var db=new Catalog();
            var player=new Character{Name="模拟角色",Journey=3,Level=120,HistoryReadable=true};
            foreach(var item in db.Items.Where(i=>i.Name!="盗贼短刀" && i.Name!="狼戒指"))
                player.Add(item.Id,"背包");
            Reader.Note(player,Offering.All[0].Material,"背包",6);
            var w=new AtlasWindow(new JournalStore(null));
            SetUp(w);
            Click(w.PactTab);
            Button[] Links()=>VisualChildren<Button>(w.StrategyRows).Where(b=>b.Tag is Item).ToArray();
            Check(Links().Length==22 && Links().All(b=>AutomationProperties.GetItemStatus(b)=="未检测") &&
                !w.ToSword.IsEnabled && w.LineLocation.Text=="尚未检测","supply preview shows no fictitious counts or missing rewards");
            Paint(w,folder,"inventory-preview");
            Click(w.IndexTab);
            var other=new Character{Index=1,Name="另一位",Journey=1,HistoryReadable=true};
            other.UnclearItems.Add(Offering.All[0].First);
            other.UnclearItems.Add(Offering.All[0].Material);
            w.Present(new List<Character>{player,other},
                "demo","test",DateTime.Today,true,10);
            void Flush()
            {
                w.UpdateLayout();
                w.Dispatcher.Invoke(()=>{},DispatcherPriority.ApplicationIdle);
                w.UpdateLayout();
            }
            void Click(Button b) { b.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));Flush(); }
            void Rail()
            {
                var labels=VisualChildren<TextBlock>(w.CategoryScroll).Where(t=>t.Name=="CategoryName").ToList();
                var totals=VisualChildren<TextBlock>(w.CategoryScroll).Where(t=>t.Name=="CategoryCount").ToList();
                double Start(TextBlock t)=>t.TranslatePoint(new Point(),w.CategoryScroll).X;
                double End(TextBlock t)=>Start(t)+t.ActualWidth;
                Check(labels.Count==40 && totals.Count==40 && totals[0].Text=="932/934" &&
                    labels.All(t=>t.ActualWidth>=t.Text.Length*t.FontSize-1 && Math.Abs(Start(t)-Start(labels[0]))<1) &&
                    totals.All(t=>Math.Abs(End(t)-End(totals[0]))<1) &&
                    AutomationProperties.GetName(w.SupplyGroups.ItemContainerGenerator.ContainerFromIndex(0))=="全部物资",
                    "all categories and supply rows align with room for counts at "+w.Width);
            }
            Flush();Rail();
            w.Width=740;w.Height=506;
            Paint(w,folder,"categories-small");Rail();
            w.Width=1190;w.Height=794;
            w.Search.Text="盗贼短刀";w.FlushSearch();
            var old=w.Items.SelectedItem;
            Check(w.States.SelectedIndex==1 && old!=null,"stock navigation starts with an unrelated missing-only query");
            Click(w.PactTab);
            var buttons=Links();
            var viewport=VisualChildren<ScrollViewer>(w.StrategyRows).First();
            Check(viewport.ScrollableHeight<1 && viewport.ScrollableWidth<1,
                "all seven supplies fit without a scrollbar at the default size");
            Check(w.RewardHeaders.IsVisible && buttons.Length==22 && buttons.Select(b=>((Item)b.Tag).Id).Distinct().Count()==22 &&
                buttons.All(b=>AutomationProperties.GetName(b)==((Item)b.Tag).Name) &&
                !VisualChildren<TextBlock>(w).Any(t=>t.Text.Contains("手动填写")) &&
                buttons.Single(b=>AutomationProperties.GetName(b)=="狼戒指").DataContext is StockReward ring && ring.Status==State.Missing &&
                AutomationProperties.GetItemStatus(buttons.Single(b=>AutomationProperties.GetName(b)=="狼骑士大盾"))=="已持有",
                "inline supply list links all 22 items with separate ownership for both rank 30 rewards");
            Paint(w,folder,"inventory-held");
            void Choose(string name,string capture="",bool switchCharacter=false)
            {
                var offer=Offering.All.Single(o=>new[]{o.Material,o.First}.Concat(o.Last).Any(i=>db.ById[i].Name==name));
                int index=w.StrategyRows.Items.Count==1?0:Array.IndexOf(Offering.All,offer);
                w.StrategyRows.ScrollIntoView(w.StrategyRows.Items[index]);
                Flush();
                double Top()=>((FrameworkElement)w.StrategyRows.ItemContainerGenerator.ContainerFromIndex(index))
                    .TranslatePoint(new Point(),w.StrategyRows).Y;
                double y=Top();
                string query=w.DeskSearch.Text;
                int filter=w.ScopeBox.SelectedIndex;
                var button=Links().Single(b=>AutomationProperties.GetName(b)==name);
                Click(button);
                CheckLocated(w,name,"誓约管理",name=="暗月戒指");
                if(capture!="") Paint(w,folder,capture);
                if(switchCharacter)
                {
                    w.Slots.SelectedIndex=1;Flush();
                    Check(!w.ReturnLink.IsVisible && w.Search.Text=="" && w.Categories.SelectedIndex==0 &&
                        w.Items.SelectedItem!=old && w.Detail.DataContext==w.Items.SelectedItem,
                        "changing character discards temporary inventory navigation");
                    return;
                }
                Click(w.ReturnLink);
                Check(w.StrategyRows.IsVisible && w.StrategyRows.SelectedIndex==index && w.LineName.Text==db.ById[offer.Material].Name &&
                    w.DeskSearch.Text==query && w.ScopeBox.SelectedIndex==filter && Math.Abs(Top()-y)<2 &&
                    w.Search.Text=="盗贼短刀" && w.States.SelectedIndex==1 && w.Items.SelectedItem==old && w.Detail.DataContext==old,
                    "return restores the supply row, viewport and previous catalog query after "+name);
            }
            foreach(var offer in Offering.All)
            foreach(int id in new[]{offer.First,offer.Material}.Concat(offer.Last))
            {
                string name=db.ById[id].Name;
                Choose(name,name=="暗月戒指"?"inventory-ring":name=="约定之证"?"inventory-material":"");
            }
            w.Width=740;w.Height=506;Flush();
            Choose("暗月戒指","inventory-ring-small");
            Paint(w,folder,"inventory-small");
            Check(w.LineLocation.Text.Contains("\n合计 6") && viewport.ScrollableWidth==0,"narrow quantities keep the total together");
            Check(!w.RewardHeaders.IsVisible && VisualChildren<TextBlock>(w.StrategyRows).Any(t=>t.Name=="Ten" && t.IsVisible) &&
                VisualChildren<TextBlock>(w.StrategyRows).Any(t=>t.Name=="Thirty" && t.IsVisible),"narrow supply rows have local tier labels");
            Choose("狼骑士大盾");
            Choose("圣枪的碎片");
            w.DeskSearch.Text="狼戒指";w.FlushDesk();w.ScopeBox.SelectedIndex=1;Flush();
            Choose("狼戒指");
            w.ScopeBox.SelectedIndex=0;w.DeskSearch.Clear();w.FlushDesk();Flush();
            w.Width=1190;w.Height=794;Flush();
            Check(w.RewardHeaders.IsVisible && !w.LineLocation.Text.Contains("\n") &&
                !VisualChildren<TextBlock>(w.StrategyRows).Any(t=>t.Name=="Ten" && t.IsVisible),
                "wide layout restores one shared reward header");
            Click(w.IndexTab);Click(w.ViewButton);Click(w.PactTab);
            Choose("暗月光剑","inventory-grid");
            Choose("暗月戒指");
            Choose("约定之证",switchCharacter:true);
            Click(w.PactTab);
            Check(w.LineLocation.Text=="库存待核对" && Links().Where(b=>AutomationProperties.GetName(b)=="暗月戒指" ||
                AutomationProperties.GetName(b)=="约定之证").Count(b=>AutomationProperties.GetItemStatus(b)=="待核对")==2,
                "another character's uncertain supply and reward stay unknown, not zero or missing");
            w.Close();
        }

        static void CheckStatus(AtlasWindow w,string tag,string color,string marker)
        {
            var rows=w.StrategyRows;
            var item=w.FirstStatus(tag);
            rows.SelectedItem=item;
            rows.ScrollIntoView(item);
            w.UpdateLayout();
            var row=(ListBoxItem)rows.ItemContainerGenerator.ContainerFromItem(item);
            var text=VisualChildren<TextBlock>(row).Single(t=>t.Name=="TagLabel");
            var icon=VisualChildren<System.Windows.Shapes.Path>(row).Single(p=>p.Name==marker);
            var chip=VisualChildren<Border>(row).Single(b=>b.Name=="TagChip");
            Check(AutomationProperties.GetItemStatus(row)==tag && text.Text==tag && text.Foreground.ToString()=="#FF"+color &&
                (tag=="顺路"?!icon.IsVisible:icon.IsVisible && icon.Data!=null && icon.Stroke.ToString()==text.Foreground.ToString()) &&
                (tag=="未解锁")==(chip.Background!=null) && (tag!="易错过" && tag!="未解锁" || text.FontWeight==FontWeights.Bold),
                "visible and accessible status remains distinct on selection: "+tag);
        }
        static void CheckThemes(AtlasWindow w,string folder)
        {
            double Luminance(Brush brush)
            {
                double Linear(double c)=>c<=.04045?c/12.92:Math.Pow((c+.055)/1.055,2.4);
                var rgb=((SolidColorBrush)brush).Color;
                return .2126*Linear(rgb.R/255d)+.7152*Linear(rgb.G/255d)+.0722*Linear(rgb.B/255d);
            }
            var pages=new[]{
                (w.IndexTab,w.IndexPage,"14191E","atlas"),(w.RouteTab,w.RowsPane,"0F1B2E","journey"),
                (w.QuestTab,w.Guide,"18191E","calendar"),(w.TrophyTab,w.RowsPane,"1B1A19","steam"),
                (w.PactTab,w.RowsPane,"141B1D","inventory")
            };
            var tabs=w.TopNav.Children.Cast<Button>().ToDictionary(b=>b,
                b=>(ink:b.Foreground.ToString(),surface:b.Background.ToString()));
            Check(tabs.Values.Select(p=>p.ink).Distinct().Count()==5 && tabs.Values.Select(p=>p.surface).Distinct().Count()==5,
                "all five tabs have independent colors before switching");
            foreach(var narrow in new[]{true,false})
            {
                w.Width=narrow?740:1920;
                w.Height=narrow?506:1000;
                foreach(var (tab,body,color,name) in pages)
                {
                    tab.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
                    Paint(w,folder,name+(narrow?"-compact":"-wide"));
                    var backgrounds=new[]{"PageRail","PageList","PageDetail","PageHover","PageSelected"}
                        .Select(k=>(Brush)w.Resources[k]).ToArray();
                    var foregrounds=new[]{"Text","Soft","Fire","Gold","PageAccent"}.Select(k=>(Brush)w.Resources[k])
                        .Concat(VisualChildren<TextBlock>(body).Where(t=>t.IsVisible && t.Name=="TagLabel").Select(t=>t.Foreground));
                    var heading=tab==w.IndexTab?w.CountLabel:tab==w.QuestTab?
                        VisualChildren<TextBlock>(w.GuideAxis).Single(t=>t.Text=="支线日历"):w.DeskTitle;
                    bool FixedTab(Button b)
                    {
                        var seat=(Border)b.Template.FindName("Seat",b);
                        return seat.Background.ToString()==tabs[b].surface &&
                            VisualChildren<TextBlock>(b).All(t=>t.Foreground.ToString()==tabs[b].ink) &&
                            VisualChildren<System.Windows.Shapes.Path>(b).Single().Stroke.ToString()==tabs[b].ink &&
                            (seat.BorderBrush.ToString()=="#FFED985C")==(b==tab);
                    }
                    Check(tabs.Keys.All(FixedTab) && heading.Foreground.ToString()==tabs[tab].ink &&
                        w.Resources["PageRail"].ToString()==tabs[tab].surface,
                        "tab labels, icons and surfaces stay fixed with one active underline: "+name+" at "+w.Width);
                    Check(body.IsVisible && body.Background.ToString()=="#FF"+color && backgrounds.Select(b=>b.ToString()).Distinct().Count()==5 &&
                        foregrounds.All(f=>backgrounds.All(b=>(Luminance(f)+.05)/(Luminance(b)+.05)>=4.5)),
                        "theme and text contrast across list, hover and selection: "+name+" at "+w.Width);
                }
            }
        }
        static void CheckHeader(AtlasWindow w)
        {
            var pin=w.StayOnTop.TranslatePoint(new Point(),w.Banner);
            Check(pin.X>w.Banner.ActualWidth-140 && pin.Y>=0 && pin.Y+w.StayOnTop.ActualHeight<=
                w.Scan.TranslatePoint(new Point(),w.Banner).Y,"pin in upper right above actions");
            var sword=w.SwordOpen;
            var scan=w.Scan;
            var pos=sword.TranslatePoint(new Point(),w.Banner);
            var other=scan.TranslatePoint(new Point(),w.Banner);
            Check(sword.IsVisible && pos.Y>=0 && pos.Y+sword.ActualHeight<=w.Banner.ActualHeight &&
                  Math.Abs(pos.Y-other.Y)<1 && Math.Abs(sword.ActualHeight-scan.ActualHeight)<1 &&
                  pos.X+sword.ActualWidth<other.X && other.X+scan.ActualWidth<=w.Banner.ActualWidth,
                  "tool and scan share the banner without overlapping");
            Check(w.SwordMark.Data!=null && new[]{sword,scan}.All(b=>
                  ((FrameworkElement)b.Content).ActualWidth+b.Padding.Left+b.Padding.Right<=b.ActualWidth),
                  "both banner actions fit their labels");
            if(w.Slots.IsVisible)
                Check(Math.Abs(w.Slots.TranslatePoint(new Point(),w.Banner).X-pos.X)<1 &&
                      Math.Abs(w.Slots.ActualWidth-(other.X+scan.ActualWidth-pos.X))<1,
                      "character selector aligned with banner actions");
            Check(w.TopNav.Children.Count==5 && Math.Abs(w.TopNav.ActualWidth-w.Banner.ActualWidth)<1 &&
                  w.TopNav.Children.Cast<Button>().All(b=>Math.Abs(b.ActualWidth-w.TopNav.ActualWidth/5)<=1),
                  "five equal tabs use the full window width");
        }
        static void Paint(Window w,string folder,string file)
        {
            w.UpdateLayout();
            w.Dispatcher.Invoke(()=>{},DispatcherPriority.ApplicationIdle);
            w.UpdateLayout();
            var content=(FrameworkElement)w.Content;
            int width=(int)Math.Ceiling(content.ActualWidth);
            int height=(int)Math.Ceiling(content.ActualHeight);
            var bitmap=new RenderTargetBitmap(width,height,96,96,PixelFormats.Pbgra32);
            bitmap.Render(content);
            if(file=="calendar" && w is AtlasWindow atlas)
            {
                var corner=atlas.GuideScroll.TranslatePoint(new Point(atlas.GuideScroll.ActualWidth-5,
                    atlas.GuideScroll.ActualHeight-5),content);
                var pixel=new byte[4];
                bitmap.CopyPixels(new Int32Rect((int)corner.X,(int)corner.Y,1,1),pixel,4,0);
                Check(pixel.Take(3).All(c=>c<50),"dark junction of the two scrollbars");
            }
            var png=new PngBitmapEncoder();
            png.Frames.Add(BitmapFrame.Create(bitmap));
            using(var output=File.Create(Path.Combine(folder,file+".png"))) png.Save(output);
        }
        static void Windows(string folder)
        {
            Directory.CreateDirectory(folder);
            var app=new Application {ShutdownMode=ShutdownMode.OnExplicitShutdown};
            var art=Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,@"..\Release\Art"));
            Icons.Folder=art;
            if(Directory.Exists(art) && Directory.EnumerateFiles(art,"*.png").Any())
            {
                var artIds=new Catalog().ById.Values.Select(i=>i.IconId).Distinct().ToArray();
                Check(artIds.Length==1101 && artIds.All(id=>Icons.Read(id,40)!=null),"all 1146 entries map to 1101 decoded 256 px PNGs");
            }
            Check(Icons.Read(-1,64)==null,"absent icon allowed");
            ItemNavigation(folder);
            var w=new AtlasWindow(new JournalStore(null));
            SetUp(w);
            Check(w.Title=="全收集图鉴" && w.BrandTitle.Text==w.Title,"consistent catalog window title");
            Check(w.Banner.HasPicture==File.Exists(Path.Combine(art,"library_hero.jpg")),
                "official local banner when installed, vector fallback otherwise");
            Check(AtlasBanner.ReadPicture(Path.Combine(folder,"missing-art"))==null,"missing background is optional");
            var glow=VisorLight.Create(false);
            Check(glow.IsFrozen && glow.Bounds.Contains(1215,116) && glow.Bounds.Contains(1263,117) &&
                  glow.Bounds.Width>650,"static dual eye flare anchored to the visor");
            Check(!VisorLight.Create(true).CanFreeze,"animated light uses an independent compositor timeline");
            if(w.Banner.HasPicture)
            {
                bool motion=SystemParameters.ClientAreaAnimation && !SystemParameters.HighContrast;
                Check(w.Banner.Animated==motion,"respect system motion settings");
                w.Banner.Visibility=Visibility.Hidden;
                Check(!w.Banner.Animated,"stop when the banner is hidden");
                w.Banner.Visibility=Visibility.Visible;
                Check(w.Banner.Animated==motion,"resume visible ember effect");
            }
            foreach(var size in new[]{new Size(724,115),new Size(724,149),new Size(844,115),new Size(1174,149),new Size(1920,149)})
            {
                var rect=AtlasBanner.Bounds(size.Width,size.Height);
                double scale=rect.Width/1920;
                Check(Math.Abs(rect.Height/scale-620)<.001 && rect.Left+1180*scale>275 &&
                      rect.Left+1470*scale<size.Width-310 && rect.Top+206*scale<size.Height,
                      "undistorted helmet and shoulder clear of controls at "+size);
            }
            Check(w.FindName("Brand")==null && w.ReferenceNote.Text=="仅供参考" && w.ReferenceNote.IsVisible,"clean banner and route disclaimer");
            Check(!w.Topmost && w.StayOnTop.IsVisible,"window pin defaults to off");
            w.StayOnTop.IsChecked=true;w.StayOnTop.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));
            Check(w.Topmost,"enable topmost without writing real preferences");
            w.StayOnTop.IsChecked=false;w.StayOnTop.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));
            Check(!w.Topmost,"disable topmost");
            Check(w.Items.Items.Count==934 && w.States.Visibility==Visibility.Collapsed,"offline browsing");
            Paint(w,folder,"atlas");
            CheckHeader(w);
            w.Width=740; w.Height=506;
            Paint(w,folder,"atlas-small");
            CheckHeader(w);
            w.Width=1190; w.Height=794;
            void Click(Button b) => b.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            IEnumerable<Button> Bands(AtlasWindow window)=>window.GuideRows.Children.OfType<Grid>().Select(row=>row.Children.OfType<Button>().Last());
            Click(w.QuestTab);
            Paint(w,folder,"calendar-preview");
            Check(w.Guide.IsVisible && !w.Desk.IsVisible && w.GuideAxis.Children.Count==12 &&
                w.GuideRows.Children.OfType<Grid>().Count()==25 &&
                FindVisualButtons(w.GuideRows).Any(b=>b.Tag is Road[] nodes && nodes.Any(n=>n.Id=="friedeSet")),
                "base preview includes the return from the painting to buy Friede's set");
            void RegionEdges(AtlasWindow window,string chapter)
            {
                window.UpdateLayout();
                var stages=new JourneyStage(new HashSet<string>(),Array.Empty<string>());
                int i=0;
                foreach(var region in window.GuideAxis.Children.OfType<Button>().Skip(1))
                {
                    var points=stages.Points(chapter,i++);
                    var stops=window.StageStops.Children.OfType<FrameworkElement>().ToArray();
                    int start=Array.FindIndex(stops,b=>AutomationProperties.GetName(b)==points.First().Name);
                    int end=Array.FindIndex(stops,b=>AutomationProperties.GetName(b)==points.Last().Name);
                    while(end+1<stops.Length && !(stops[end+1] is Button)) end++;
                    double X(FrameworkElement el)=>el.TranslatePoint(new Point(),window.Guide).X;
                    Check(Math.Abs(X(region)-X(stops[start]))<=1 &&
                        Math.Abs(X(region)+region.ActualWidth-X(stops[end])-stops[end].ActualWidth)<=1,
                        "region boundary matches "+points.First().Name);
                }
            }
            RegionEdges(w,"游戏本体");
            Check(!w.NextGuide.IsEnabled && w.GuideAction.Text.Contains("检测"),"preview never suggests a character action");
            Check(!w.LocateStage.IsVisible && w.GuideProgress.Text.Contains("预览"),"guest has no assumed stage");
            Check(w.GuidePlan.Content.ToString().Contains("规划选项") &&
                Bands(w).All(button=>((DockPanel)button.Content).Children.OfType<TextBlock>().Any(t=>t.Text.EndsWith(" 步")) &&
                    !((DockPanel)button.Content).Children.OfType<TextBlock>().Any(t=>t.Text.StartsWith("必做")||t.Text.StartsWith("可选"))),
                "preview has step counts, no false current goal or mandatory labels");
            var other=FindVisualButtons(w.GuideRows).SingleOrDefault(b=>AutomationProperties.GetName(b)=="预览白色影子敌对路线");
            if(other!=null)
            {
                Click(other);
                Check(w.StoryTitle.Text.Contains("敌对路线预览") && w.StoryCards.Children.Count==8 &&
                    !FindVisualButtons(w.StoryCards).Any(b=>b.IsVisible),"friendly branch can preview all eight hostile steps without editing");
                Click(w.StoryBack);
            }
            Click(w.SnowGuide);RegionEdges(w,"绘画世界");
            Check(w.GuideAxis.Children.Count==5 && w.GuideRows.Children.OfType<Grid>().Count()==4,"Ashes also shows the painter return from the Ringed City");
            Click(w.RingGuide);Paint(w,folder,"calendar-ring");RegionEdges(w,"环印城");
            Check(w.GuideAxis.Children.Count==7 && w.GuideRows.Children.OfType<Grid>().Count()==7,"seven Ringed City quest rows");
            Click(FindVisualButtons(w.GuideRows).Single(b=>b.Tag is Road[] ns && ns.Any(n=>n.Id=="gael")));
            Click(FindVisualButtons(w.Timeline).Single(b=>AutomationProperties.GetName(b).Contains("艾雷德尔礼拜所")));
            w.UpdateLayout();
            Check(w.GuideAxis.Children.Count==5 && w.BrowsedRegion=="艾雷德尔礼拜堂" && w.TaskHeadline.Text.Contains("交付"),
                "the painter step returns to the Ashes chapel instead of using Gael's fire");
            Click(w.GuideClose);Click(w.BaseGuide);
            Click((Button)w.GuideAxis.Children[2]);
            Check(w.GuideRows.Children.OfType<Grid>().Count()==25,"browsing keeps all rows");
            Click(w.RegionFilter);
            Check(Bands(w).Any() && w.GuideRows.Children.OfType<Grid>().Count()<24,"focus one phase");
            Click((Button)w.GuideAxis.Children[0]);
            Check(w.GuideRows.Children.OfType<Grid>().Count()==25,"clear the phase filter");
            Click(w.RouteTab);
            Check(w.StrategyRows.Items.Count>80 && w.Sections.Items.Count==4 && !w.IndexPage.IsVisible,
                "guest route preview, three laps and combined view");
            Paint(w,folder,"journey");
            Click(w.OptionsButton);
            Paint(w,folder,"plan-options");
            Check(w.Branch.IsVisible&&w.FinalBox.Items.Count==5,"branch and ending alternatives");
            w.PathBox.SelectedIndex=2;
            Click(w.OptionsButton);
            w.DeskSearch.Text="郑重道谢";w.FlushDesk();
            Check(w.LineName.Text=="郑重道谢" && w.ShowItem.IsVisible,"replan after priority choice");
            w.AreaBox.SelectedItem="法兰要塞";
            Check(w.StrategyRows.Items.Count==1 && w.NextLinks.Children.Count>=2,"filter by region and link to prerequisites");
            Paint(w,folder,"journey-detail");
            CheckStatus(w,"易错过","FF9282","TagSymbol");
            Click((Button)w.NextLinks.Children[1]);
            Check(w.PriorStep.IsVisible && w.LineName.Text.Contains("海泽尔") && w.DeskSearch.Text=="","branch into a prerequisite");
            Click(w.PriorStep);
            Check(w.DeskSearch.Text=="郑重道谢"&&w.AreaBox.SelectedItem.ToString()=="法兰要塞","restore target and filters");
            Click(w.Delay);
            w.ScopeBox.SelectedIndex=5;
            Check(w.StrategyRows.Items.Count==1 && w.CheckOff.Content.ToString()=="取消延后","delay a specific item");
            Click(w.CheckOff);
            w.ScopeBox.SelectedIndex=0;
            w.DeskSearch.Text="郑重道谢";w.FlushDesk();
            Check(w.LineName.Text=="郑重道谢","undo a manual postponement");
            Click(w.ShowItem);
            CheckLocated(w,"郑重道谢","周目规划");
            Click(w.ReturnLink);
            Check(w.DeskSearch.Text=="郑重道谢" && w.LineName.Text=="郑重道谢","return keeps route context");
            Click(w.TrophyTab);
            Check(w.StrategyRows.Items.Count==43 && !w.CheckOff.IsEnabled,"preview cannot confirm account achievements");
            Click(w.IndexTab);
            Icons.Folder=Path.Combine(folder,"missing-art");
            var plain=new AtlasBanner();
            plain.Measure(new Size(900,150));
            plain.Arrange(new Rect(0,0,900,150));
            Check(!plain.HasPicture && VisualTreeHelper.GetDrawing(plain)!=null,"offline fallback draws successfully");
            Icons.Folder=art;
            Check(((ListBoxItem)w.Categories.ItemContainerGenerator.ContainerFromIndex(0)).ActualHeight>=33,
                "sufficient category row height");
            w.ViewButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Paint(w,folder,"grid");
            Check(w.Tiles.IsVisible && !w.Items.IsVisible && w.Tiles.Items.Count>100 &&
                w.Tiles.ItemContainerGenerator.ContainerFromIndex(100)==null,"grid virtualisation");
            var target=((Entry[])w.Tiles.Items[1])[1];
            w.Items.SelectedItem=target;
            Check(target.TileSelected && w.Detail.DataContext==target,"tile and detail selection");
            w.ViewButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(w.Items.SelectedItem==target && !w.Tiles.IsVisible,"view switch preserves selection");
            var team=Reader.Read(Fixture(),CancellationToken.None);
            team[0].Name="无火的余灰";
            Reader.Note(team[0],0x40000175,"背包",1);
            Reader.Note(team[0],0x40000175,"仓库",8);
            var db=new Catalog();
            foreach(var i in db.Items.Where((i,n)=>n%4!=1 && !i.Achievement))
                team[0].Add(i.Id,"背包");
            w.Present(team,"example","example",new DateTime(2026,12,12,12,30,00),true,182);
            w.PactTab.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Paint(w,folder,"covenants");
            CheckHeader(w);
            w.StrategyRows.SelectedIndex=5;
            Check(w.RewardHeaders.IsVisible && w.LineName.Text=="发青舌头" && w.LineLocation.Text.Contains("仓库 8") &&
                w.LineLocation.Text.Contains("合计 9"),"per character material counts on the covenant page");
            Check(w.StrategyRows.Items.Count==7 && w.ToSword.IsEnabled,"inventory preview available after scan");
            w.StrategyRows.SelectedIndex=6;
            Check(!w.ToSword.IsVisible,"spear material has no farming link");
            Click(w.RouteTab);
            Check(w.PathBox.SelectedIndex==0 && w.DeskSearch.Text=="","preview settings stay out of saved role");
            int expanded=w.StrategyRows.Items.Count;
            w.ShowTransit.IsChecked=false;
            w.ShowTransit.RaiseEvent(new RoutedEventArgs(CheckBox.ClickEvent));
            Check(w.StrategyRows.Items.Count<=expanded,"collapse optional transit points");
            Paint(w,folder,"journey-veteran");
            w.Width=740;w.Height=506;
            Paint(w,folder,"journey-small");
            CheckHeader(w);
            Click(w.OptionsButton);
            Paint(w,folder,"choices-small");
            Click(w.ReviewSteps);
            Check(w.ScopeBox.SelectedIndex==6 && w.StrategyRows.Items.Count>=180,"review current progress");
            w.Width=1190;w.Height=794;
            Click(w.TrophyTab);
            w.StrategyRows.SelectedIndex=8;
            Paint(w,folder,"achievements");
            Check(w.LineName.Text=="所有的肢体动作" && w.MissingOnly.IsVisible,"gesture completion detail");
            Click(w.MissingOnly);
            Check(w.ScopeBox.SelectedIndex==3 && w.StrategyRows.Items.Count>0,"view remaining trophy items");
            Click(w.MissingOnly);
            CheckStatus(w,"待确认","D4B3FF","LineGlyph");
            w.StrategyRows.SelectedIndex=8;
            Click(w.CheckOff);
            Check(w.OtherCount.Text=="1 / 43","manual account confirmation");
            CheckStatus(w,"手动确认","9DC7FC","LineGlyph");
            Paint(w,folder,"achievement-manual");
            Click(w.CheckOff);
            Check(w.OtherCount.Text=="0 / 43","reversible confirmation");
            w.IndexTab.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            w.Categories.SelectedIndex=1;
            w.Search.Text="郑重道谢"; w.FlushSearch();
            Check(w.Items.Items.Count==1 && w.Warning.Visibility==Visibility.Visible && w.States.SelectedIndex==1,
                  "detected missing list, trophy filter + gesture caution");
            Paint(w,folder,"gesture");
            Check(AutomationProperties.GetName(w.Scan)=="重新检测" &&
                AutomationProperties.GetName(w.Categories.ItemContainerGenerator.ContainerFromIndex(1))=="成就所需" &&
                AutomationProperties.GetName(w.Items.ItemContainerGenerator.ContainerFromIndex(0)).Contains("郑重道谢"),
                "accessible control, category and result names");
            Check(w.Evidence.Text.Contains("先召唤海泽尔"),"visible time-sensitive hint");
            Click(w.Pin);
            Click(w.RouteTab);
            w.GoalBox.SelectedIndex=2;
            Check(w.GoalBox.SelectedItem.ToString().EndsWith("1") && w.StrategyRows.Items.Count>0,"item tracking produces a targeted journey");
            w.DeskSearch.Text="郑重道谢";w.FlushDesk();
            Check(w.LineName.Text=="郑重道谢" && w.CheckOff.IsEnabled,"locate current missing tracked item");
            Click(w.CheckOff);
            Check(w.StrategyRows.Items.Count==0,"marked item vanishes from pending tasks");
            w.ScopeBox.SelectedIndex=4;
            Check(w.LineName.Text=="郑重道谢" && w.CheckOff.Content.ToString()=="撤销标记","undo is offered in history");
            Click(w.CheckOff);
            Click(w.IndexTab);
            Check(w.Search.Text=="郑重道谢" && ((Entry)w.Detail.DataContext).Status==State.Missing,"planning never changes observed ownership");
            Click(w.Pin);
            Check(w.StockText.Text.Contains("背包 ×1") && w.StockText.Text.Contains("仓库 ×8") &&
                  w.Gifts.Children.Count==3,"current offering locations and thresholds");
            w.Stock.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            CheckLocated(w,"发青舌头","返回");
            Check(w.Stock.Visibility==Visibility.Collapsed,"offering does not link to itself");
            ((Button)w.Gifts.Children[1]).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            CheckLocated(w,"幻肢戒指","返回");
            Paint(w,folder,"offering");
            w.ReturnLink.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(w.Detail.DataContext==w.Items.SelectedItem && w.States.SelectedIndex==1 &&
                w.Categories.SelectedIndex==1 && w.Search.Text=="郑重道谢","return to current search and status");
            Click(w.ClearSearch); w.FlushSearch();
            Check(w.Search.Text=="" && !w.ClearSearch.IsVisible,"collection clear resets query and hides cross");
            w.Categories.SelectedIndex=4;
            w.Width=860; w.Height=570;
            Paint(w,folder,"compact");
            w.ViewButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Paint(w,folder,"rings-grid");
            w.ViewButton.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(w.Groups.Visibility==Visibility.Visible && w.Related.Children.Count>=2,"related rings");
            w.Width=740; w.Height=506; w.Categories.SelectedIndex=3;
            w.States.SelectedIndex=0;
            w.Items.SelectedItem=w.Items.Items.Cast<Entry>().OrderByDescending(e=>e.Item.Name.Length).First();
            w.Items.ScrollIntoView(w.Items.SelectedItem);
            Paint(w,folder,"min");
            Check(w.ProgressLine.ActualWidth<240 && w.Progress.ActualWidth<=w.ProgressLine.ActualWidth,
                "compact progress clear of the illustration");
            w.Width=740; w.Height=790;
            Paint(w,folder,"tall");
            w.Width=1760; w.Height=960;
            Paint(w,folder,"wide");
            var banner=new AtlasBanner();
            var hero=new Window {Content=new Border{Background=Ink.Brush("#111214"),Child=banner},Width=1740,Height=290};
            SetUp(hero);
            Paint(hero,folder,"crimson");
            hero.Close();
            Check(w.Hero.ActualHeight>150 && w.ProgressLine.ActualWidth==300,
                "panoramic header at desktop width");
            w.Slots.SelectedIndex=1;
            Check(w.Items.Items.Cast<Entry>().Any(e=>e.Item.Id==0x20000000+20001) &&
                  w.Items.Items.Cast<Entry>().All(e=>e.Item.Id!=0x20000000+20000),"switch character refreshes progress");
            var total=w.Summary.Text;
            Check(w.Categories.IsVisible && w.SupplyGroups.IsVisible && w.SupplyGroups.SelectedIndex==-1,"supply categories always expanded");
            w.SupplyGroups.SelectedIndex=0;
            Check(w.Summary.Text==total && w.Items.Items.Count==212 && w.SupplyGroups.Items.Count==29 && w.SupplyGroups.IsVisible,
                "appendix has separate totals and groups");
            w.Width=1190; w.Height=794;
            w.SupplyGroups.SelectedValue="原素与营火";
            w.SupplyGroups.BringIntoView(new Rect(0,0,120,168));
            Paint(w,folder,"supply-groups");
            Check(w.Items.Items.Count==2 && w.Items.Items.Cast<Entry>().All(x=>x.Item.Group=="原素与营火"),
                "flask group filters independently");
            w.SupplyGroups.SelectedIndex=0;
            w.Search.Text="耳朵"; w.FlushSearch();
            Paint(w,folder,"supplies");
            Check(w.Items.Items.Cast<Entry>().Any(e=>e.Item.Name=="约定之证"),"appendix alias");
            w.Categories.SelectedIndex=0;
            Check(w.Categories.SelectedIndex==0 && w.Categories.IsVisible && w.SupplyGroups.IsVisible && w.SupplyGroups.SelectedIndex==-1 &&
                w.Groups.Visibility==Visibility.Collapsed,"return to collection");
            Check(((Entry)w.Items.SelectedItem).Item.Name=="约定之证","exact alias before walkthrough matches");
            w.Categories.SelectedIndex=3;
            w.Search.Text="螺旋剑的残破碎片"; w.FlushSearch();
            Check(w.AllResults.Visibility==Visibility.Visible && w.Items.Items.Count==0,"widen search offered");
            w.AllResults.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Check(((Entry)w.Items.SelectedItem).Item.Name=="螺旋剑的残破碎片","widen keeps keywords");
            w.Search.Text="__zeroResultsXYZ"; w.FlushSearch();
            Check(w.NoMatches.Visibility==Visibility.Visible && w.Detail.DataContext==null,"no stale detail");
            w.Close();
            var preview=new AtlasWindow(new JournalStore(null));
            SetUp(preview);
            var veteran=new Character{Name="无火的余灰",Level=120,Journey=3,HistoryReadable=true,Steam=ExampleSteam()};
            foreach(var item in db.Items.Where(i=>i.Achievement && i.Name!="郑重道谢" && i.Cycle<3))
                veteran.Add(item.Id,"背包");
            preview.Present(new List<Character>{veteran},"example","example",DateTime.Today,true,15);
            Check(preview.Message.Text=="" && preview.OpenFolder.ToolTip.ToString().Contains("复用备份已校验"),
                "quiet footer, receipt available on demand");
            Click(preview.TrophyTab);
            preview.StrategyRows.SelectedIndex=1;
            Paint(preview,folder,"steam");
            Check(preview.OtherCount.Text=="36 / 43" && !preview.CheckOff.IsVisible,"cache results are read-only");
            CheckStatus(preview,"已解锁","8BD6B2","LineGlyph");
            CheckStatus(preview,"未解锁","FF9986","LineGlyph");
            preview.Width=740;preview.Height=506;
            Paint(preview,folder,"steam-small");
            Check(preview.PlaceTag.ActualHeight<26 && preview.PlaceTag.Text.EndsWith("Steam 本地未解锁"),
                "compact achievement detail fits the cache state on one line");
            preview.Width=1190;preview.Height=794;
            preview.ScopeBox.SelectedIndex=1;
            Check(preview.StrategyRows.Items.Count==7 && preview.ScopeBox.SelectedItem.ToString()=="未解锁","filter remaining Steam goals");
            Click(preview.RouteTab);
            Paint(preview,folder,"third");
            Check(preview.Sections.Items.Count==1 && preview.DeskTitle.Text.StartsWith("第 3 周目"),
                "completed endings do not add extra laps");
            Check(preview.OtherCount.FontFamily.Source.StartsWith("Segoe UI") &&
                Typography.GetNumeralStyle(preview.OtherCount)==FontNumeralStyle.Lining &&
                Typography.GetNumeralAlignment(preview.OtherCount)==FontNumeralAlignment.Tabular,
                "Steam count uses tabular lining numerals");
            preview.ExtraBox.SelectedIndex=1;
            CheckStatus(preview,"顺路","84C5E9","TagSymbol");
            Paint(preview,folder,"journey-optional");
            CheckThemes(preview,folder);
            preview.Close();
            var side=new AtlasWindow(new JournalStore(null));
            SetUp(side);
            var questHero=new Character{Name="无火的余灰",Level=120,Journey=3,HistoryReadable=true,Steam=ExampleSteam()};
            questHero.Facts.Goods[0x400001ea]=5;
            questHero.Facts.Dead.UnionWith(new[]{"gundyr","vordt"});
            questHero.Facts.Fires.UnionWith(new[]{"不死聚落","磔罚森林","法兰要塞"});
            foreach(var i in db.Items.Where(i=>i.Set!="白影" && i.Name!="郑重道谢" &&
                i.Name!="暗色伪装戒指" && i.Name!="盗贼短刀" && i.Name!="恢复" && i.Name!="薄暮护符" && i.Name!="呼叫")) questHero.Add(i.Id,"背包");
            side.Present(new List<Character>{questHero},"demo","test",DateTime.Today,true,10);
            Click(side.RouteTab);
            side.GoalBox.SelectedIndex=0;
            side.ExtraBox.SelectedIndex=1;
            side.DlcBox.SelectedIndex=0;
            Check(side.Sections.Items.Count==1 && side.DeskTitle.Text.StartsWith("第 3 周目"),
                "achievement mode and base-game extras stay in the third journey");
            side.AreaBox.SelectedItem="不死聚落";
            side.DeskSearch.Text="被污染的防火女灵魂";side.FlushDesk();side.UpdateLayout();
            Check(side.StrategyRows.Items.Count==1 && side.LineLocation.Text.Contains("不死聚落阶段") &&
                side.LineLocation.Text.Contains("传火祭祀场") && side.LifeDue.Text.Contains("最晚 · 击败深渊监视者前") &&
                !side.Deadline.Text.Contains("建议"),"stage filter retains the Firelink detour and route deadline");
            side.AreaBox.SelectedIndex=0;
            side.DeskSearch.Text="海泽尔";side.FlushDesk();side.UpdateLayout();
            Check(side.ClearDeskSearch.IsVisible,"planning search offers clear button");
            Click(side.ClearDeskSearch);side.FlushDesk();
            Check(side.DeskSearch.Text=="","planning search clear");
            side.DeskSearch.Text="敌对白色影子";side.FlushDesk();
            Check(side.StrategyRows.Items.Count>=5,"white shade steps searchable on the main route");
            Click(side.QuestTab);
            Paint(side,folder,"calendar");
            Check(side.Guide.IsVisible && side.GuideScope.SelectedIndex==0 &&
                side.GuidePlan.Content.ToString().Contains("顺路拿奖励"),"open on the active journey");
            Check(side.GuideLabel.Text.Contains("海泽尔") && side.GuideAction.Text.Contains("磔罚森林") && side.Ember.IsVisible,
                "next action displays the precise task and fire");
            Check(side.Beat.HasAnimatedProperties==SystemParameters.ClientAreaAnimation,"guide follows system animation settings");
            Click(side.RingGuide);
            side.GuideScope.SelectedIndex=1;
            side.GuideSearch.Text="盖尔";
            side.UpdateLayout();
            double oldGuideX=side.GuideScroll.HorizontalOffset;
            Click(side.NextGuide);
            Paint(side,folder,"calendar-next");
            Check(side.GuideAxis.Children.Count==12 && side.GuideScope.SelectedIndex==0 && side.Desk.IsVisible &&
                side.TaskHeadline.Text.Contains("海泽尔") && side.BrowsedRegion=="活祭品之路","global guide opens the exact upcoming task across editions");
            Click(side.GuideClose);side.UpdateLayout();
            Check(side.GuideAxis.Children.Count==7 && side.GuideScope.SelectedIndex==1 && side.GuideSearch.Text=="盖尔" &&
                Math.Abs(side.GuideScroll.HorizontalOffset-oldGuideX)<1,"guide restores search, chapter, and scroll position");
            side.GuideSearch.Clear();side.GuideScope.SelectedIndex=0;
            Click(side.BaseGuide);side.UpdateLayout();
            string progress=side.GuideProgress.Text;
            Check(progress.Contains("法兰要塞") && progress.Contains("活祭品之路") && side.StageStops.Children.Count>50,
                "current phase and precise landmark from this character");
            Thumb ScrollThumb(string part)=>((ScrollBar)side.GuideScroll.Template.FindName(part,side.GuideScroll)).Track.Thumb;
            void Begin(Thumb thumb)=>thumb.RaiseEvent(new DragStartedEventArgs(0,0){RoutedEvent=Thumb.DragStartedEvent});
            void Finish(Thumb thumb,bool cancel=false)=>thumb.RaiseEvent(new DragCompletedEventArgs(0,0,cancel){RoutedEvent=Thumb.DragCompletedEvent});
            var vertical=ScrollThumb("PART_VerticalScrollBar");
            Begin(vertical);
            Check(side.FireScroll.IsVisible,"vertical scrollbar keeps the full fire strip");
            Finish(vertical);
            Button Fire(string name)=>side.StageStops.Children.OfType<Button>().Single(b=>AutomationProperties.GetName(b)==name);
            var woodsFire=Fire("磔罚森林");
            var farronFire=Fire("法兰要塞");
            Check(woodsFire.Background is LinearGradientBrush && farronFire.Background is LinearGradientBrush &&
                !(Fire("要塞外围").Background is LinearGradientBrush) && !(Fire("灰烬审判者古达").Background is LinearGradientBrush),
                "only lit fires glow, including the selected fire, never inferred boss stops");
            var horizontal=ScrollThumb("PART_HorizontalScrollBar");
            double oldFires=side.FireScroll.HorizontalOffset,oldRegion=side.GuideScroll.HorizontalOffset;
            Begin(horizontal);
            var moving=side.GuideRows.Children.OfType<Grid>().First().Children.OfType<Canvas>().First();
            double Left(FrameworkElement b)=>b.TranslatePoint(new Point(),side.Guide).X;
            RegionEdges(side,"游戏本体");
            double x0=Left(moving),f0=Left(farronFire);
            var destination=Fire("教宗沙力万");
            var distance=Left(destination)-Left(farronFire);
            for(int part=1;part<=4;part++)
            {
                var delta=distance*part/4;
                side.GuideScroll.ScrollToHorizontalOffset(oldRegion+delta);
                side.UpdateLayout();
                RegionEdges(side,"游戏本体");
                Check(Math.Abs(Left(moving)-x0+delta)<1.1 && Math.Abs(Left(farronFire)-f0+delta)<1.1 &&
                    moving.Opacity==1,"live full-colour drag sample "+part);
            }
            Paint(side,folder,"calendar-scrub");
            double moved=side.GuideScroll.HorizontalOffset;
            Check(side.BrowsedRegion.Contains("冷冽谷") && moved>oldRegion && side.FireScroll.HorizontalOffset>oldFires &&
                Math.Abs(Left(moving)-x0-Left(farronFire)+f0)<1.1 && moving.Opacity==1 &&
                side.GuideProgress.Text==progress,"thumb pans names and full-colour nodes in lockstep without changing progress");
            side.GuideScroll.ScrollToHorizontalOffset(moved-183);
            side.UpdateLayout();
            double liveX=Left(moving);
            Check(Math.Abs(liveX-x0-(oldRegion-moved+183))<1.1 && Math.Abs(Left(farronFire)-f0-liveX+x0)<1.1,
                "mid-drag updates are continuous in fire pixels");
            Finish(horizontal);
            side.UpdateLayout();
            Check(Math.Abs(Left(moving)-liveX)<1 && moving.Opacity==1,"release does not repaint a different page");
            Begin(horizontal);
            side.GuideScroll.ScrollToHorizontalOffset(oldRegion);
            side.UpdateLayout();
            Finish(horizontal,true);
            side.UpdateLayout();
            Check(Math.Abs(side.FireScroll.HorizontalOffset-oldFires)<1,"cancel keeps the fire strip aligned");
            // Exercise the ScrollBar itself, not just ScrollToHorizontalOffset.
            Begin(horizontal);
            double prior=Left(moving);
            for(int i=0;i<3;i++)
            {
                horizontal.RaiseEvent(new DragDeltaEventArgs(12,0){RoutedEvent=Thumb.DragDeltaEvent});
                side.UpdateLayout();
                Check(Left(moving)<prior-1 && moving.Opacity==1 &&
                    Math.Abs(Left(moving)-x0-Left(farronFire)+f0)<1.1,"real WPF thumb delta pans ruler and cards before release");
                prior=Left(moving);
            }
            Paint(side,folder,"calendar-drag");
            Finish(horizontal);
            side.UpdateLayout();
            Check(Math.Abs(Left(moving)-prior)<1 && side.GuideProgress.Text==progress,"thumb-up holds final rendered offset");
            Click((Button)side.GuideAxis.Children[7]);Click(side.RegionFilter);
            side.GuideSearch.Text="白色影子";
            Check(side.GuideProgress.Text==progress && side.BrowsedRegion.Contains("冷冽谷"),"browsing does not move the confirmed position");
            Click(side.LocateStage);
            Check(side.GuideSearch.Text=="" && side.BrowsedRegion.Contains("活祭品之路"),"return to the current stage");
            Click((Button)side.GuideAxis.Children[0]);
            bool HasStory(string name)=>Bands(side).Any(b=>AutomationProperties.GetName(b).StartsWith(name));
            side.GuideScope.SelectedItem="必做支线";
            Check(HasStory("海泽尔") && !HasStory("白色影子"),"mandatory story filter");
            side.GuideScope.SelectedItem="可选支线";
            Check(!HasStory("海泽尔") && HasStory("白色影子"),"optional stories never become mandatory when enabled");
            side.GuideScope.SelectedIndex=0;
            Button Pin(string key)=>FindVisualButtons(side.GuideRows).Single(b=>b.Tag is Road[] nodes && nodes.Any(n=>n.Id==key));
            Button Cutoff(string name)=>FindVisualButtons(side.GuideRows).Single(b=>AutomationProperties.GetName(b)==name);
            double Center(FrameworkElement item)=>item.TranslatePoint(new Point(item.ActualWidth/2,0),side.Guide).X;
            bool Aligned(Button pin,string fire)=>Math.Abs(Center(pin)-Center(Fire(fire)))<1.1;
            side.GuideSearch.Text="白色影子";
            Click(Fire("高墙下方"));
            Paint(side,folder,"calendar-white-eight");
            var whiteRow=side.GuideRows.Children.OfType<Grid>().Single(g=>(g.Tag as QuestState)?.Story.Id=="Q15");
            var actions=FindVisualButtons(whiteRow).Where(b=>b.Tag is Road[]).ToArray();
            Check(actions.Length==8 && actions.Select(b=>b.TranslatePoint(new Point(),whiteRow).Y).Distinct().Count()==1 &&
                actions.Count(b=>((Road[])b.Tag)[0].Fire=="传火祭祀场")==5 && whiteRow.Height<=90 &&
                actions.All(b=>b.Content is StackPanel p && p.Children.Count==3 &&
                    ((TextBlock)p.Children[2]).Tag is NodeWindow && b.ActualHeight+24<=whiteRow.Height) &&
                actions.Skip(1).Select((b,i)=>Left(b)>=Left(actions[i])+actions[i].Width).All(ok=>ok),
                "eight three-line cards above the deadline strip, including five visits to Firelink");
            Button Range(Grid row,string id)=>FindVisualButtons(row).Single(b=>b.Tag is Road r && r.Id==id);
            bool Spans(Button b,string first,string last)=>Math.Abs(Center(b)-b.ActualWidth/2+59-Center(Fire(first)))<1.1 &&
                Math.Abs(Center(b)+b.ActualWidth/2-(Left(Fire(last))+Fire(last).ActualWidth-3))<1.1;
            Check(Spans(Range(whiteRow,"yoel"),"高墙下方","深渊监视者") &&
                Math.Abs(Left(Range(whiteRow,"yuria"))-Left(actions[1]))<1.1 &&
                Math.Abs(Left(Range(whiteRow,"yoel"))-Left(actions[0]))<1.1,
                "same-fire windows begin at the matching card, not a different step");
            Check(FindVisualButtons(whiteRow).Count(b=>AutomationProperties.GetName(b).EndsWith("定位步骤"))==8,
                "all eight steps stay reachable from the fixed index");
            var keys=FindVisualButtons(whiteRow).Where(b=>AutomationProperties.GetName(b).EndsWith("定位步骤")).ToArray();
            Click(keys.Last());side.UpdateLayout();
            Check(Math.Abs(Center(actions.Last())-Center(side.ScaleNeedle))<2 && Left(keys.First())>=0 &&
                !side.Desk.IsVisible,"last index reveals the return step on the same track");
            Click(keys.First());side.UpdateLayout();
            Check(Aligned(actions[0],"高墙下方") && Math.Abs(Center(actions[0])-Center(side.ScaleNeedle))<2,
                "index returns to recruitment without opening details");
            Click(keys[3]);side.UpdateLayout();
            var fireSoulOffset=side.GuideScroll.HorizontalOffset;
            Click(Pin("paleSoul"));Paint(side,folder,"calendar-soul");
            Check(Math.Abs(side.GuideScroll.HorizontalOffset-fireSoulOffset)<1 &&
                side.LineLocation.Text.Contains("不死聚落阶段 · 传火祭祀场") && side.LifeDue.Text.Contains("击败深渊监视者前"),
                "inspecting White Shadow step four keeps the story in place");
            var setupHint=Cutoff("白色影子 · 前往屏幕外的截止点");
            Check(setupHint.IsVisible && ((TextBlock)setupHint.Content).Text.Contains("4·5·6") &&
                Left(setupHint)+setupHint.ActualWidth<=side.Guide.ActualWidth-side.DeskSide.ActualWidth+1,
                "with the shop present the setup hint keeps steps four through six beside details");
            void LocateFire()=>Click(FindVisualButtons(side.Timeline).Single(b=>AutomationProperties.GetName(b)=="定位营火"));
            LocateFire();side.UpdateLayout();
            Check(Math.Abs(Center(Fire("传火祭祀场"))-Center(side.ScaleNeedle))<2,"explicitly locate Firelink");
            Click(side.GuideClose);side.UpdateLayout();
            Check(Math.Abs(side.GuideScroll.HorizontalOffset-fireSoulOffset)<1,"close returns to original story position");
            Check(side.ClearGuideSearch.IsVisible,"calendar clear visible when filtered");
            Click(side.ClearGuideSearch);side.UpdateLayout();
            Check(side.GuideSearch.Text=="" && !side.ClearGuideSearch.IsVisible && HasStory("海泽尔"),"calendar clear restores other stories");
            Click(side.LocateStage);
            side.GuideScope.SelectedItem="路线取舍";side.UpdateLayout();
            var choice=Cutoff("希里丝 · 路线取舍");
            Check(choice.IsVisible && ((TextBlock)choice.Content).Text.Contains("海泽尔") &&
                ((TextBlock)choice.Content).Text.Contains("发青舌头"),"visible decision and consequences in the row");
            Paint(side,folder,"calendar-sirris");
            Click(choice);Paint(side,folder,"calendar-sirris-detail");
            Check(side.Condition.Text.Contains("海泽尔") && side.Deadline.Text.Contains("洗点") &&
                !side.ConfirmQuest.IsVisible,"explain choice and rebirth without prompting for completion");
            Click(side.GuideClose);Click(side.LocateStage);side.UpdateLayout();
            var heysel=Cutoff("海泽尔 · 最晚 · 击败深渊监视者前");
            Check(((TextBlock)heysel.Content).Text.Contains("1·2·3") && ((TextBlock)heysel.Content).Text.Contains("击败深渊监视者前") &&
                FindVisualButtons(side.GuideRows).Select(b=>b.Content).OfType<TextBlock>()
                    .Any(t=>t.Text.Contains("进入伊鲁席尔地下监牢前") || t.Text.Contains("击败教宗沙力万前")),
                "calendar uses full dungeon and boss event names");
            Paint(side,folder,"calendar");
            var away=Cutoff("海泽尔 · 前往屏幕外的截止点");
            Check(away.IsVisible && ((TextBlock)away.Content).Text.Contains("击败深渊监视者前") &&
                Left(away)+away.ActualWidth<Left(heysel),"a partly clipped deadline has one unobstructed navigation hint");
            Click(away);side.UpdateLayout();
            Check(side.GuideProgress.Text.Contains("击败深渊监视者前") && side.TaskHeadline.Text.Contains("召唤海泽尔") &&
                !Cutoff("海泽尔 · 前往屏幕外的截止点").IsVisible,"edge hint reveals the correct step and yields to the real label");
            Click(side.GuideClose);Click(side.LocateStage);side.UpdateLayout();
            heysel=Cutoff("海泽尔 · 最晚 · 击败深渊监视者前");
            var heyselRow=side.GuideRows.Children.OfType<Grid>().Single(g=>(g.Tag as QuestState)?.Story.Id=="Q14");
            Check(Spans(Range(heyselRow,"heysel"),"要塞遗迹","深渊监视者"),"summoning has a continuous bar through the Watchers cutoff");
            Check(Aligned(Pin("heyselInv"),"磔罚森林") && Center(Pin("tongue"))>Center(Pin("heyselInv")) && Center(Pin("tongue"))<Center(Pin("heysel")) &&
                Aligned(Pin("heysel"),"要塞遗迹") && Aligned(heysel,"深渊监视者"),"detour stays in story order, with summoning and cutoff at the correct fires");
            Check(Pin("heysel").BorderBrush.ToString()!=Pin("paleInv").BorderBrush.ToString(),"urgent mandatory and optional tasks have distinct colours");
            Click(Fire("幽邃主教群"));
            Paint(side,folder,"calendar-cathedral");
            Check(Aligned(heysel,"深渊监视者") && !Aligned(heysel,"幽邃主教群"),
                "the Watchers marker never drifts to Deacons while browsing");
            Check(Pin("paleInv").BorderBrush.ToString()!=Pin("pale2").BorderBrush.ToString(),
                "later optional steps do not inherit the immediate deadline");
            var kept=side.GuideScroll.HorizontalOffset;
            Click(Pin("tongue"));Paint(side,folder,"calendar-tongue");
            Check(Math.Abs(kept-side.GuideScroll.HorizontalOffset)<1,"opening a detour keeps current view");
            LocateFire();side.UpdateLayout();
            Check(Math.Abs(Center(Fire("罗莎莉亚的寝室"))-Center(side.ScaleNeedle))<2,
                "the detour links to Rosaria's real location");
            var backToKeep=FindVisualButtons(side.Timeline).Single(b=>AutomationProperties.GetName(b).StartsWith("折返 要塞遗迹"));
            Click(backToKeep);Paint(side,folder,"calendar-return");
            Check(side.GuideProgress.Text.Contains("要塞遗迹") && side.LifeDue.Text.Contains("监视者") &&
                Math.Abs(Center(Fire("要塞遗迹"))-Center(side.ScaleNeedle))<2,"action jumps to task location");
            Click(side.GuideClose);
            Click(Cutoff("海泽尔 · 最晚 · 击败深渊监视者前"));Paint(side,folder,"calendar-deadline");
            Check(Math.Abs(Center(Fire("深渊监视者"))-Center(side.ScaleNeedle))<2 && side.GuideProgress.Text.Contains("击败深渊监视者前"),
                "deadline jumps to event separately");
            Click(side.GuideClose);
            Click(Fire("罗莎莉亚的寝室"));Click(side.RegionFilter);
            Check(HasStory("海泽尔") && !HasStory("白色影子"),"region filters use action locations, not recommended spans");
            Click(side.LocateStage);side.UpdateLayout();
            Check(Aligned(Pin("paleInv"),"法兰要塞") && Aligned(Pin("pale2"),"离街废屋"),"separate hostile windows before Watchers and Pontiff");
            var full=FindVisualButtons(side.GuideRows).Single(b=>AutomationProperties.GetName(b)=="白色影子 · 支线全局");
            Click(full);
            Paint(side,folder,"story-full");
            Check(side.FullStory.IsVisible && side.StoryCards.Children.Count==8 && side.StoryTitle.Text.Contains("2 / 8") &&
                side.StoryRail.ScrollableWidth>0,"full story includes both confirmed steps and future maps");
            var currentOffset=side.StoryRail.HorizontalOffset;
            Click(side.StoryRight);
            side.UpdateLayout();
            Check(side.StoryRail.HorizontalOffset>currentOffset,"scroll story forward");
            side.StoryRail.ScrollToRightEnd();
            Paint(side,folder,"story-end");
            Click(side.StoryCurrent);side.UpdateLayout();
            Check(Math.Abs(side.StoryRail.HorizontalOffset-currentOffset)<1,"return to current story step");
            Click(side.StoryBack);
            Check(!side.FullStory.IsVisible && side.GuideScope.SelectedIndex==0,"back preserves calendar scope");
            side.GuideScroll.ScrollToRightEnd();
            Paint(side,folder,"calendar-late");
            Check(side.GuideScroll.HorizontalOffset>0 && Math.Abs(side.AxisScroll.HorizontalOffset-side.AxisScroll.ScrollableWidth)<1 &&
                full.TranslatePoint(new Point(),side.Guide).X>=0,"late maps keep the axis aligned and the global entry visible");
            Check(Aligned(Pin("pale2"),"离街废屋"),"second invasion remains aligned at the right edge");
            side.GuideScroll.ScrollToLeftEnd();
            Click(Pin("paleInv"));
            LocateFire();Paint(side,folder,"calendar-limit");
            Check(side.GuideProgress.Text.Contains("要塞外围") && side.LifeDue.Text.Contains("最晚") &&
                side.LineLocation.Text.Contains("法兰要塞") && !side.ConfirmQuest.IsVisible,"exact hard deadline linked to reachable fire");
            side.Guide.RaiseEvent(new System.Windows.Input.MouseButtonEventArgs(System.Windows.Input.Mouse.PrimaryDevice,0,
                System.Windows.Input.MouseButton.Left){RoutedEvent=UIElement.PreviewMouseLeftButtonDownEvent});
            Check(!side.Desk.IsVisible && side.GuideProgress.Text==progress,"calendar background closes without resetting the page");
            Click(Bands(side).First(b=>AutomationProperties.GetName(b).StartsWith("白色影子")));
            Paint(side,folder,"calendar-shop");
            Check(side.Instruction.Text.Contains("暗色伪装戒指") && !side.Instruction.Text.Contains("圣典") &&
                side.Timeline.Children.OfType<StackPanel>().All(panel=>!panel.IsVisible),"no unrelated purchases or history above the fold");
            Click(side.GuideClose);
            Click(Pin("pale2"));
            Paint(side,folder,"calendar-detail");
            var latePin=Pin("pale2");
            double lateY=latePin.TranslatePoint(new Point(),side.GuideScroll).Y;
            Check(lateY>=0 && lateY+latePin.ActualHeight<=side.GuideScroll.ViewportHeight+1,"opening a late step reveals its full row");
            Click(side.OpenStory);
            Check(side.FullStory.IsVisible && side.StoryCards.Children.Count==8,"later segment still opens the entire quest");
            Click(side.StoryBack);
            Check(side.GuideClose.IsVisible && side.LineName.Text=="白色影子" && side.Timeline.IsVisible,"open the calendar detail pane");
            Check(side.LifeDue.Text.Contains("教宗") && side.Instruction.Text.Contains("猎犬") && !side.ConfirmQuest.IsVisible,
                "second band shows its own action and cannot confirm a different step");
            Button Jump()=>side.LinkedActions.Children.OfType<Button>().Single();
            Check(side.PlaceTag.Text.Contains("可选支线"),"optional label in quest details");
            Click(Jump());
            Paint(side,folder,"linked-route");
            Check(side.LineName.Text.Contains("第二次入侵") && side.PlaceTag.Text.Contains("可选支线"),"calendar opens correct route step");
            Click(Jump());
            Check(side.GuideClose.IsVisible && side.LineName.Text=="白色影子" && side.LifeDue.Text.Contains("教宗"),
                "route returns to matching segment");
            Click(side.RouteTab);
            Click(side.PriorStep);
            Check(side.DeskSearch.Text=="敌对白色影子","previous route filters restored");
            side.DeskSearch.Text="治愈黑暗印记，与白色影子敌对";side.FlushDesk();
            Click(Jump());
            Check(side.Instruction.Text.Contains("印记") && !side.ConfirmQuest.IsVisible &&
                AutomationProperties.GetName(Jump()).Contains("治愈黑暗印记"),"exact substep inside a multi-step bar");
            Click(side.GuideClose);
            Click(side.GuidePlan);
            Check(side.Choices.IsVisible && side.ExtraBox.SelectedItem.ToString()=="顺路多拿支线奖励","calendar links to current plan options");
            side.ExtraBox.SelectedIndex=0;
            Click(side.PlanCalendar);
            Check(side.GuideScope.SelectedItem.ToString()=="已入规划" && HasStory("海泽尔") && !HasStory("白色影子"),
                "mandatory-only plan reflected in assigned calendar");
            side.GuideScope.SelectedIndex=0;
            Check(HasStory("海泽尔") && !HasStory("白色影子") && !HasStory("希里丝"),"only assigned current work in the calendar");
            Paint(side,folder,"calendar-required");
            var todo=side.GuideRows.Children.OfType<Grid>().Select(g=>(QuestState)g.Tag).ToList();
            Check(todo.All(q=>q.Required && q.ThisRound),"no unrequested optional branch in the default view");
            side.GuideScope.SelectedItem="即将错过";
            Check(HasStory("海泽尔") && !HasStory("白色影子"),"optional lockout does not leak into urgency");
            side.GuideSearch.Text="白色影子";
            Check(!Bands(side).Any(),"search respects urgency");
            side.GuideScope.SelectedIndex=0;
            Check(!Bands(side).Any(),"search cannot override the current plan");
            Click(side.GuideList);
            Check(side.StrategyRows.Items.Count==0,"list search respects mandatory-only plan");
            side.DeskSearch.Clear();side.FlushDesk();
            Check(side.StrategyRows.Items.Count==todo.Count,"current list and current calendar agree");
            Click(side.QuestTab);
            side.GuideScope.SelectedItem="全部支线";
            Click(Bands(side).First(b=>AutomationProperties.GetName(b).StartsWith("白色影子")));
            Check(side.LinkedActions.Children.Count==0 && side.QuestOpen.IsVisible && !side.ConfirmQuest.IsVisible &&
                side.PlaceTag.Text.Contains("未排入本轮"),"unplanned story can be tracked without a fake link");
            Click(side.QuestOpen);
            Click(side.GuideClose);
            Click(side.LocateStage);
            Check(HasStory("白色影子"),"explicit pin survives mandatory-only mode");
            Click(Bands(side).First(b=>AutomationProperties.GetName(b).StartsWith("白色影子")));
            Click(side.QuestOpen);
            Check(!HasStory("白色影子") && !side.Desk.IsVisible,"unpin removes optional reminders and stale detail");
            Click(side.RouteTab);
            side.DeskSearch.Text="熄灭三座祭火";side.FlushDesk();
            Check(side.PlaceTag.Text.Contains("路线前置"),"access and travel requirements are not NPC quests");
            side.DeskSearch.Text="击败深渊监视者";side.FlushDesk();
            var reviewLink=(Button)side.NextLinks.Children[0];
            Check(((string)reviewLink.ToolTip).StartsWith("海泽尔 · ") && !((string)reviewLink.ToolTip).Contains("\n") &&
                ((string)reviewLink.ToolTip).Contains("召唤海泽尔"),"only scheduled lockouts at the boss in required mode");
            Click(reviewLink);
            Check(side.StrategyRows.Items.Count==1 && side.LineName.Text=="海泽尔","gate list agrees with reminder");
            side.DeskSearch.Text="白色影子";side.FlushDesk();
            Check(side.StrategyRows.Items.Count==0,"gate search never broadens to unrelated quests");
            Click(side.QuestTab);
            Click(side.GuidePlan);side.ExtraBox.SelectedIndex=1;
            side.DeskSearch.Text="敌对白色影子";side.FlushDesk();
            Click(side.PlanCalendar);
            Check(HasStory("白色影子"),"compatible optional quest joins assigned calendar");
            side.GuideScope.SelectedIndex=0;
            Check(!side.Desk.IsVisible && side.Guide.IsVisible,"close without leaving calendar");
            side.Width=740;side.Height=506;
            Paint(side,folder,"calendar-small");
            Check(Aligned(Pin("heysel"),"要塞遗迹") && Aligned(Cutoff("海泽尔 · 最晚 · 击败深渊监视者前"),"深渊监视者"),"compact fire alignment");
            Check(side.GuideScroll.ViewportHeight>=100,"compact calendar fits a complete task");
            Click(Bands(side).First(b=>AutomationProperties.GetName(b).StartsWith("白色影子")));
            Paint(side,folder,"calendar-small-detail");
            Click(side.GuideClose);
            side.UpdateLayout();
            Click(FindVisualButtons(side.GuideRows).Single(b=>AutomationProperties.GetName(b)=="白色影子 · 支线全局"));
            Paint(side,folder,"story-small");
            Click(side.StoryBack);
            side.GuideSearch.Text="郑重道谢";
            Check(Bands(side).Count()==1 && AutomationProperties.GetName(Bands(side).Single()).StartsWith("海泽尔"),"search scheduled rewards");
            side.GuideSearch.Clear();
            side.Width=1190;side.Height=794;
            Click(side.GuideList);
            Paint(side,folder,"quests");
            Check(side.QuestHead.IsVisible && side.Sections.Items.Count==18 && side.Timeline.IsVisible,"independent quest tab");
            side.SelectAllStories();
            Check(side.StrategyRows.Items.Count==34,"all 34 quests, including DLC");
            side.DeskSearch.Text="白色影子";side.FlushDesk();
            Paint(side,folder,"white-shade");
            Check(side.LineName.Text=="白色影子" && side.QuestOpen.IsVisible,"Q15 timeline");
            string shop=side.Instruction.Text;
            Click(side.ConfirmQuest);
            Check(shop!=side.Instruction.Text && side.Instruction.Text.Contains("塔的钥匙"),"advance the selected story");
            Click(side.Timeline.Children.OfType<Button>().Single(b=>AutomationProperties.GetName(b).StartsWith("完整步骤")));
            var undo=FindVisualButtons(side.Timeline).First(b=>AutomationProperties.GetName(b)=="撤销标记");
            Click(undo);
            Check(shop==side.Instruction.Text,"undo updates story and route");
            Click(side.QuestOpen);
            Check(side.QuestOpen.Content.ToString()=="取消追踪","pin a quest");
            side.DeskSearch.Text="治愈黑色印记";side.FlushDesk();
            Check(side.StrategyRows.Items.Count>0,"sigil alias finds the task");
            side.Width=740;side.Height=506;
            Paint(side,folder,"quests-small");
            Click(side.RouteTab);
            Check(side.DeskSearch.Text=="敌对白色影子" && side.ScopeBox.IsVisible,"return to filtered route");
            side.Width=1190;side.Height=794;
            side.DeskSearch.Text="击败深渊监视者";side.FlushDesk();
            Paint(side,folder,"before-watchers");
            Check(side.LineName.Text=="击败深渊监视者" && side.NextLinks.Children[0] is Button,
                "boss checkpoint links to the unfinished quests");
            Click((Button)side.NextLinks.Children[0]);
            Check(side.QuestHead.IsVisible && side.DeskTitle.Text.Contains("深渊监视者前"),"scoped deadline checklist");
            Click(side.RouteTab);
            side.DeskSearch.Text="郑重道谢";side.FlushDesk();
            Click(Jump());
            Check(side.TaskHeadline.Text.Contains("召唤海泽尔") && AutomationProperties.GetName(Jump()).Contains("郑重道谢"),
                "reward opens its actual summon and links back to the reward");
            // Both pictured rows use a pair of cards under one bonfire. Several
            // recommendations and a real lockout share the same Pontiff endpoint.
            side.Close();
            side=new AtlasWindow(new JournalStore(null));
            SetUp(side);
            var guideHero=new Character{Name="无火的余灰",Level=105,Journey=3,HistoryReadable=true};
            guideHero.Facts.Goods[0x400001ea]=5;
            guideHero.Facts.Fires.UnionWith(new[]{"伊鲁席尔街道","幽儿希卡教会","离街废屋"});
            guideHero.Facts.Dead.UnionWith(new[]{"gundyr","vordt","sage","deacons","watchers","wolnir"});
            side.Present(new List<Character>{guideHero},"demo","test",DateTime.Today,true,10);
            side.TargetStories("幻肢戒指");
            Click(side.QuestTab);
            side.GuideScope.SelectedIndex=0;
            Check(HasStory("罗莎莉亚誓约") && !HasStory("李奥纳德") &&
                !Bands(side).Any(b=>b.Tag is Road[] nodes && nodes.Any(n=>n.Id=="leonEnd"||n.Id=="orb"||n.Id=="leon")),
                "covenant only, no Leonhard on this route");
            side.GuideSearch.Text="李奥纳德";
            Check(!Bands(side).Any(),"unrelated story names excluded from focused search");
            side.GuideSearch.Text="幻肢戒指";
            Click(Pin("pledge"));side.UpdateLayout();
            Check(side.PlaceTag.Text.Contains("幻肢戒指") && side.Instruction.Text.Contains("10 条") &&
                side.LineName.Text=="罗莎莉亚誓约","show the actual goal and cumulative tier");
            Paint(side,folder,"calendar-rosaria");
            Click(side.OpenStory);
            Check(side.StoryCards.Children.Count==7 &&
                side.PreviewPlan.Stories.Single(q=>q.Story.Id=="Q04").FullChain.Skip(4)
                    .Select(n=>n.Id).SequenceEqual(new[]{"blackOrb","leonEnd","leonSet"}),
                "full Leonhard story includes separate orb pickup, revenge and shop visit");
            Click(side.StoryBack);Click(side.GuideClose);
            side.GuideSearch.Clear();Click(side.RouteTab);
            side.TargetStories("安里的直剑","微笑面具");
            Click(side.QuestTab);
            // Confirm the earlier encounter as the player would after Farron.
            side.GuideScope.SelectedItem="全部支线";
            Click(Pin("paleInv"));side.UpdateLayout();
            Check(side.ConfirmQuest.IsVisible && side.ConfirmQuest.Content.ToString()=="确认做过" &&
                side.TaskHeadline.Text.Contains("首次入侵"),"only the specific missing encounter is offered for correction");
            Check(side.Instruction.Text.Contains("做过这一步吗") && !side.Instruction.Text.Contains("前往"),
                "a blocked encounter asks for history rather than directing another attempt");
            Click(side.ConfirmQuest);
            Click(side.GuideClose);Click(side.LocateStage);
            Check(HasStory("白色影子") && HasStory("安里与霍拉斯"),"two independent quest deadlines at Pontiff");
            Grid Lane(string id)=>side.GuideRows.Children.OfType<Grid>().Single(g=>((QuestState)g.Tag).Story.Id==id);
            Button Badge(string id)=>FindVisualButtons(Lane(id)).Single(b=>b.Tag is QuestLimit lim && lim.Event=="pontiff");
            void VerifyPontiff(string name)
            {
                side.UpdateLayout();
                Click(Fire("离街废屋"));side.UpdateLayout();
                Paint(side,folder,name);
                bool Within(string key,string first,string after)=>Center(Pin(key))>Center(Fire(first)) &&
                    Left(Pin(key))+Pin(key).ActualWidth<=Left(Fire(after))+1;
                Check(Aligned(Pin("meet"),"幽儿希卡教会") && Within("saveAnri","幽儿希卡教会","离街废屋") &&
                    Aligned(Pin("pale2"),"离街废屋") && Within("paleSet","离街废屋","教宗沙力万"),
                    name+" groups same-stage cards without pushing the other row into the boss");
                foreach(string key in new[]{"Q02","Q15"})
                {
                    var badge=Badge(key);
                    var card=Pin(key=="Q02"?"saveAnri":"pale2");
                    string number=((TextBlock)((StackPanel)card.Content).Children[0]).Text.Split(' ')[0];
                    Check(Aligned(badge,"教宗沙力万") && ((TextBlock)badge.Content).Text==
                        number+"  最晚 · 击败教宗沙力万前" &&
                        ((TextBlock)badge.Content).ActualWidth<badge.ActualWidth && badge.IsVisible,
                        name+" one full lockout caption in "+key);
                }
                var visit=Pin("meet");
                void Hover(RoutedEvent evt)=>visit.RaiseEvent(new System.Windows.Input.MouseEventArgs(
                    System.Windows.Input.Mouse.PrimaryDevice,0){RoutedEvent=evt});
                Hover(UIElement.MouseEnterEvent);side.UpdateLayout();
                Check(Aligned(Badge("Q02"),"教宗沙力万") && ((TextBlock)Badge("Q02").Content).Text=="5  建议 · 击败教宗沙力万前",
                    name+" suggestion replaces the badge in place");
                Hover(UIElement.MouseLeaveEvent);side.UpdateLayout();
                Check(((TextBlock)Badge("Q02").Content).Text.StartsWith("6  最晚"),name+" lockout restored after hover");
            }
            VerifyPontiff("calendar-pontiff");
            side.Width=740;side.Height=610;VerifyPontiff("calendar-pontiff-small");
            side.Width=1920;side.Height=1000;VerifyPontiff("calendar-pontiff-wide");
            Click(Badge("Q02"));side.UpdateLayout();
            Check(side.TaskHeadline.Text.Contains("救下安里") && side.GuideProgress.Text.Contains("击败教宗沙力万前") &&
                Math.Abs(Center(Fire("教宗沙力万"))-Center(side.ScaleNeedle))<1.1,
                "the merged event jumps to the exact hard step and named boss");
            Click(side.GuideClose);Click(side.RouteTab);
            side.PainterReturn();
            Click(side.PlanCalendar);side.UpdateLayout();
            Check(HasStory("盖尔与画家") && side.GuideAxis.Children.Count==5,
                "pending painter delivery opens in Ashes even though the quest originates in the Ringed City");
            side.GuideScope.SelectedIndex=0;
            Click(Pin("painter"));side.UpdateLayout();
            Click(FindVisualButtons(side.Timeline).Single(b=>AutomationProperties.GetName(b)=="‹ 上一步"));
            side.UpdateLayout();
            Check(side.Desk.IsVisible && side.TaskHeadline.Text.Contains("盖尔") && side.PlaceTag.Text.Contains("已完成") &&
                side.GuideAxis.Children.Count==7,"explicit cross-DLC history opens without broadening the task filter");
            Click(side.GuideClose);side.UpdateLayout();
            Check(HasStory("盖尔与画家") && side.GuideAxis.Children.Count==5 && side.GuideScope.SelectedIndex==0,
                "closing history restores the active painter map and scope");
            Click(side.RingGuide);
            Check(!HasStory("盖尔与画家"),"finished DLC segment does not demand a second Gael fight");
            side.Close();
            StockNavigation(folder);
            QuestWindows(folder);
            LifeWindows(folder);
            var pick=ScanWindow.Preview();
            Check(pick.Title.EndsWith(w.Title),"save window branding");
            SetUp(pick); Paint(pick,folder,"picker");
            Check(!pick.Start.IsEnabled,"missing destination blocks scan");
            pick.Close();
            app.Shutdown();
        }
    }
}
