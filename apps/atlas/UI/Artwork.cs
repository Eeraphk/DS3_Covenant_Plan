using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace EmberAtlas
{
    // Original vector motifs. Shared by the category rail and item medallion.
    public static class Ink
    {
        public static Brush Brush(string hex)
        {
            var brush=new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));
            brush.Freeze(); return brush;
        }
        static readonly Dictionary<string,string> Icons=new Dictionary<string,string>{
            {"全部图鉴","M1,4 L6,3 12,5 18,3 23,4 23,20 18,19 12,21 6,19 1,20 Z M12,5 V21 M4,8 L9,9 M4,12 L9,13 M15,9 L20,8 M15,13 L20,12"},
            {"成就所需","M5,3 L19,3 Q19,14 12,15 Q5,14 5,3 Z M5,5 H1 Q1,12 8,12 M19,5 H23 Q23,12 16,12 M12,15 V19 M7,22 L10,19 H14 L17,22 Z"},
            {"武器","M22,2 L21,8 10,17 7,14 16,3 Z M5,11 L13,19 M8.5,15.5 L3,21 M2,19 L5,22 M11,13 L19,5"},
            {"盾牌","M12,1 L22,5 20,15 17,19 12,23 7,19 4,15 2,5 Z M12,2 V22 M4,8 L12,11 20,8"},
            {"防具","M4,14 L4,8 Q4,3 12,2 Q20,3 20,8 L20,14 18,19 14,22 14,14 19,11 12,12 5,11 10,14 10,22 6,19 Z M12,1 L12,8 M4,8 L12,9 20,8 M7,16 L8,19 M17,16 L16,19"},
            {"戒指","M5,8 A9,9 0 1 0 19,8 L16,6 M8,6 L5,8 M9,10 A6,6 0 1 0 15,10 M7,4 L10,1 H14 L17,4 12,10 Z M7,4 H17 M10,1 L12,4 14,1"},
            {"魔法","M12,1 L17,8 12,17 7,8 Z M12,1 V17 M12,17 V23 M3,6 L2,14 12,21 22,14 21,6 M7,8 H17 M3,3 L5,5 M21,3 L19,5"},
            {"咒术","M12,23 C-2,21 6,11 5,8 Q8,8 9,12 C8,6 15,6 13,1 Q20,5 17,12 L20,9 Q24,20 12,23 Z M12,23 C6,19 13,16 13,12 Q19,18 12,23"},
            {"奇迹","M7,2 L17,2 15,7 Q21,10 21,16 L3,16 Q3,10 9,7 Z M12,16 V21 M10,21 L12,19 14,21 12,23 Z M5,12 H19 M2,3 L5,6 M22,3 L19,6"},
            {"肢体动作","M10,4 A2,2 0 1 0 14,4 A2,2 0 1 0 10,4 M1,2 L5,10 9,13 9,16 6,23 M23,2 L19,10 15,13 15,16 18,23 M4,2 L8,8 12,9 16,8 20,2 M9,23 L12,18 15,23"},
            {"誓约","M12,1 L16,7 23,6 18,13 19,17 12,23 5,17 6,13 1,6 8,7 Z M12,6 L15,12 12,17 9,12 Z M12,17 V22 M6,13 H9 M15,13 H18"},
            {"特殊道具","M8,2 H16 V5 H8 Z M10,5 V9 L5,13 4,20 8,23 H16 L20,20 19,13 14,9 V5 M5,14 Q9,11 12,14 Q15,17 19,14 M8,19 L9,16"},
            {"篝火","M16,1 L9,17 M11,4 L19,8 M4,23 L20,18 M4,18 L20,23 M9,19 C2,17 7,13 6,10 L10,13 M13,19 Q18,15 16,11 Q23,18 13,19"},
            {"搜索","M18,10 A8,8 0 1 0 2,10 A8,8 0 1 0 18,10 M16,16 L22,22"},
            {"位置","M12,23 Q4,14 4,9 A8,8 0 1 1 20,9 Q20,14 12,23 Z M15,9 A3,3 0 1 0 9,9 A3,3 0 1 0 15,9"},
            {"备份","M12,1 L21,5 V12 Q20,19 12,23 Q4,19 3,12 V5 Z M7,12 L11,16 17,9"}
        };
        public static Geometry Icon(string name) => Geometry.Parse(Icons[name]);
    }

    public sealed class AtlasBanner : FrameworkElement
    {
        // The unmodified Steam library image lives in the same local-only folder
        // as item icons. Its absence must never prevent offline use.
        readonly BitmapSource picture=ReadPicture(Icons.Folder);
        internal bool HasPicture => picture!=null;
        DrawingGroup glint;
        Window owner;
        internal bool Animated {get;private set;}
        public AtlasBanner()
        {
            if(!HasPicture) return;
            glint=VisorLight.Create(false);
            Loaded+=(s,e)=>{
                owner=Window.GetWindow(this);
                if(owner!=null) owner.StateChanged+=Motion;
                SystemParameters.StaticPropertyChanged+=Motion;
                Motion(this,e);
            };
            IsVisibleChanged+=(s,e)=>Motion(this,EventArgs.Empty);
            Unloaded+=(s,e)=>{
                SystemParameters.StaticPropertyChanged-=Motion;
                if(owner!=null) owner.StateChanged-=Motion;
                owner=null;
                Motion(this,e);
            };
        }
        void Motion(object sender,EventArgs e)
        {
            bool play=owner!=null && IsVisible && owner.WindowState!=WindowState.Minimized &&
                SystemParameters.ClientAreaAnimation && !SystemParameters.HighContrast;
            if(Animated==play) return;
            Animated=play;
            glint=VisorLight.Create(play);
            InvalidateVisual();
        }
        static readonly Lazy<DrawingGroup> Scene=new Lazy<DrawingGroup>(Paint);
        internal static BitmapSource ReadPicture(string folder)
        {
            const string expected="695A2F66F740578A784085C6C653D5A6BA60F43FD18D060075C507C5B6B02275";
            var file=Path.Combine(folder,"library_hero.jpg");
            try
            {
                if(!File.Exists(file) || (File.GetAttributes(folder)&FileAttributes.ReparsePoint)!=0 ||
                   (File.GetAttributes(file)&FileAttributes.ReparsePoint)!=0) return null;
                using(var stream=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read))
                using(var sha=SHA256.Create())
                {
                    if(stream.Length!=279538 || BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","")!=expected)
                        return null;
                    stream.Position=0;
                    var image=new JpegBitmapDecoder(stream,BitmapCreateOptions.IgnoreColorProfile,BitmapCacheOption.OnLoad).Frames[0];
                    image.Freeze();
                    return image;
                }
            }
            catch(Exception ex) when(ex is IOException || ex is UnauthorizedAccessException || ex is FormatException ||
                ex is NotSupportedException || ex is System.Security.SecurityException || ex is CryptographicException)
            { return null; }
        }

        internal static Rect Bounds(double width,double height)
        {
            double focus=width*.555-Math.Max(0,1040-width)*.12;
            double scale=Math.Max(height*1.39/620,Math.Min(width*.81/1920,height*1.66/620));
            // At the narrowest widths keep the right pauldron (x=1470)
            // clear of the 278 px actions, 25 px inset and 8 px gap.
            focus=Math.Min(focus,width-311-(1470-1260)*scale);
            return new Rect(focus-1260*scale,0,1920*scale,620*scale);
        }

        void DrawPicture(DrawingContext dc)
        {
            var image=Bounds(ActualWidth,ActualHeight);
            // At the minimum window width clouds would otherwise sit under the
            // heading and progress. Fade later in that case, leaving the face lit.
            double left=Math.Max(.14,Math.Min(.47,(256-image.Left)/image.Width));
            var fade=new LinearGradientBrush{StartPoint=new Point(0,0),EndPoint=new Point(1,0)};
            fade.GradientStops.Add(new GradientStop(Colors.Transparent,0));
            fade.GradientStops.Add(new GradientStop(Color.FromArgb(54,0,0,0),left));
            fade.GradientStops.Add(new GradientStop(Colors.Black,Math.Min(.58,left+.29)));
            fade.GradientStops.Add(new GradientStop(Colors.Black,.728));
            fade.GradientStops.Add(new GradientStop(Color.FromArgb(75,0,0,0),.89));
            fade.GradientStops.Add(new GradientStop(Colors.Transparent,1));
            fade.Freeze();
            dc.PushOpacityMask(fade);
            dc.DrawImage(picture,image);
            double scale=image.Width/1920;
            // Taper the flare before it reaches either control cluster.
            double origin=image.Left+glint.Bounds.Left*scale;
            double spread=glint.Bounds.Width*scale;
            double first=Math.Min(.25,Math.Max(0,(254-origin)/spread));
            double last=Math.Max(.70,Math.Min(1,(ActualWidth-309-origin)/spread));
            var glareMask=new LinearGradientBrush{StartPoint=new Point(first,0),EndPoint=new Point(last,0)};
            glareMask.GradientStops.Add(new GradientStop(Colors.Transparent,0));
            glareMask.GradientStops.Add(new GradientStop(Colors.Black,.22));
            glareMask.GradientStops.Add(new GradientStop(Colors.Black,.78));
            glareMask.GradientStops.Add(new GradientStop(Colors.Transparent,1));
            glareMask.Freeze();
            dc.PushOpacityMask(glareMask);
            dc.PushTransform(new MatrixTransform(scale,0,0,scale,image.Left,image.Top));
            dc.DrawDrawing(glint);
            dc.Pop();
            dc.Pop();
            dc.Pop();
            // Lower-edge scrim for the transition to the dark catalog panels.
            var shade=new LinearGradientBrush(Color.FromArgb(0,17,18,20),Color.FromArgb(152,17,18,20),90);
            shade.GradientStops[0].Offset=.73;
            shade.Freeze();
            dc.DrawRectangle(shade,null,new Rect(RenderSize));
        }

        protected override void OnRender(DrawingContext dc)
        {
            if (ActualHeight<1 || ActualWidth<1) return;
            dc.PushClip(new RectangleGeometry(new Rect(RenderSize)));
            if(HasPicture)
            {
                DrawPicture(dc);
                dc.Pop();
                return;
            }
            double scale=Math.Max(ActualWidth/1200,ActualHeight/150);
            dc.PushTransform(new MatrixTransform(scale,0,0,scale,(ActualWidth-1200*scale)*.6,ActualHeight-150*scale));
            dc.DrawDrawing(Scene.Value);
            dc.Pop(); dc.Pop();
        }
        private static DrawingGroup Paint()
        {
            var scene=new DrawingGroup();
            var rnd=new Random(745);
            Func<string,Brush> ink=Ink.Brush;
            Func<string,Color> col=s=>(Color)ColorConverter.ConvertFromString(s);
            using(var d=scene.Open())
            {
                Action<string,string> shape=(color,path)=>d.DrawGeometry(ink(color),null,Geometry.Parse(path));
                Action<Brush,double,double,double,double> rect=(b,x,y,w,h)=>d.DrawRectangle(b,null,new Rect(x,y,w,h));
                Action<Brush,double,double,double> glow=(b,x,y,r)=>d.DrawEllipse(b,null,new Point(x,y),r,r);
                rect(ink("#131416"),0,0,1200,150);
                d.DrawEllipse(new RadialGradientBrush(col("#A66A45"),col("#0037332A")),null,new Point(636,95),404,140);
                var haze=ink("#0BFFE2A7");
                for(int i=0;i<90;i++)
                    d.DrawEllipse(haze,null,new Point(305+rnd.Next(615),rnd.Next(130)),rnd.Next(9,120),rnd.Next(1,6));
                glow(ink("#38E7BF8A"),652,71,33);
                glow(ink("#B655392D"),652,71,30);
                d.DrawEllipse(null,new Pen(ink("#D4FDB36B"),1.1),new Point(652,71),31,31);
                var stone=ink("#332A26");
                for(int i=0;i<43;i++)
                {
                    int x=300+rnd.Next(620),y=rnd.Next(58,116),w=rnd.Next(4,17);
                    rect(ink("#50362922"),x,y,w,150-y);
                    if(i%3==0) rect(ink("#50362922"),x+w/2,y-10,2,13);
                }
                shape("#42352C","M240,105 L310,70 351,86 389,79 402,91 501,64 525,83 577,80 654,117 689,93 752,76 808,93 984,60 1000,150 250,150Z");
                // Pointed roofs, paired lancets and tracery, seen through mist.
                Action<int,int,int,int> spire=(x,y,w,top)=>{
                    rect(stone,x-w/2,y,w,150-y);
                    rect(stone,x-w/2-1,y,w+2,3);
                    d.PushTransform(new TranslateTransform(x,y));
                    d.PushTransform(new ScaleTransform(w/18.0,top/40.0));
                    shape("#332A26","M-9,1 L-7,-8 -3,-15 0,-40 3,-15 7,-8 9,1 Z");
                    d.Pop();d.Pop();
                    rect(stone,x,y-top-5,1,10);
                    for(int j=0;j<2;j++) rect(ink("#906C49"),x-3+j*5,y+6,1,6);
                };
                spire(446,64,18,25); spire(466,56,13,35); spire(490,40,23,27);
                spire(505,50,9,20); spire(525,62,17,29); spire(545,65,9,25);
                spire(567,80,13,18); spire(800,66,18,36); spire(833,52,13,26); spire(855,70,20,36);
                shape("#251F1D","M200,90 L345,70 391,85 433,74 465,95 501,79 514,88 548,89 568,105 604,110 633,130 724,124 763,96 801,92 856,68 1030,95 1030,150 200,150Z");
                var bridge=ink("#251F1D");
                rect(bridge,550,89,245,6);
                for(int i=0;i<9;i++)
                {
                    d.PushTransform(new TranslateTransform(554+27*i,93));
                    shape("#251F1D","M0,0 H27 V49 H23 V21 Q23,8 13,3 Q4,8 4,21 V49 H0 Z");
                    rect(bridge,0,-8,4,9); d.Pop();
                }
                shape("#171716","M184,99 L290,80 410,89 430,99 450,95 509,108 535,120 578,124 605,133 690,132 714,108 746,110 777,106 840,90 890,77 1035,108 1035,150 184,150 Z");
                var fade=new LinearGradientBrush { StartPoint=new Point(0,.5),EndPoint=new Point(1,.5) };
                foreach(var stop in new[]{Tuple.Create(0.0,"#131416"),Tuple.Create(.25,"#FA131416"),Tuple.Create(.48,"#33131416"),Tuple.Create(.64,"#11131416"),Tuple.Create(.82,"#FA131416"),Tuple.Create(1.0,"#131416")})
                    fade.GradientStops.Add(new GradientStop(col(stop.Item2),stop.Item1));
                rect(fade,0,0,1200,150);
                // Campfire and falling embers.
                glow(new RadialGradientBrush(col("#DDFF7925"),col("#00F96111")),716,117,57);
                shape("#130F0D","M635,150 L664,136 684,128 687,124 708,120 727,120 749,128 782,133 824,150Z");
                shape("#F19A3D","M697,120 Q710,112 707,103 L713,109 Q717,100 715,85 Q727,98 722,109 L729,104 Q726,110 733,119 L718,124Z");
                shape("#FFE4A0","M705,119 L714,113 714,118 719,103 721,114 725,111 728,120 718,123Z");
                shape("#1C1714","M711,124 L726,78 716,73 718,71 728,74 734,57 737,58 732,76 742,80 740,82 730,80 717,124Z");
                shape("#F9A55D","M715,122 L729,80 730,81 718,120Z");
                var coal=ink("#FF973F");
                for(int i=0;i<65;i++)
                {
                    int x=686+rnd.Next(65),y=117+rnd.Next(13);
                    rect(i%5==0?coal:ink("#201916"),x,y,rnd.Next(2,8),rnd.Next(1,4));
                }
                for(int i=0;i<170;i++)
                {
                    int x=rnd.Next(380,930),y=rnd.Next(15,150);
                    if(i<70) {x=696+rnd.Next(66)+(125-y)/3;y=60+rnd.Next(72);}
                    glow(i%4==0?coal:ink("#8ECF8151"),x,y,.28+rnd.NextDouble()*.85);
                }
            }
            scene.Freeze(); return scene;
        }
    }
}
