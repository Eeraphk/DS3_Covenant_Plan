using System;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace EmberAtlas
{
    // Reproducible Windows shell icon from the same original vector as the header.
    internal static partial class Tests
    {
        static byte[] IconPart(int side)
        {
            var drawing=new DrawingVisual();
            using(var canvas=drawing.RenderOpen())
            {
                canvas.PushTransform(new ScaleTransform(side/32.0,side/32.0));
                canvas.DrawRoundedRectangle(Ink.Brush("#171719"),new Pen(Ink.Brush("#B79059"),1.2),
                    new Rect(1,1,30,30),6,6);
                canvas.PushTransform(new TranslateTransform(4,3.5));
                var paint=new LinearGradientBrush(Color.FromRgb(252,219,148),Color.FromRgb(250,116,53),90);
                var pen=new Pen(paint,side<=24 ? 2.35 : 1.95) {
                    StartLineCap=PenLineCap.Round,EndLineCap=PenLineCap.Round,LineJoin=PenLineJoin.Round };
                canvas.DrawGeometry(null,pen,Ink.Icon("篝火"));
                canvas.Pop(); canvas.Pop();
            }
            var bitmap=new RenderTargetBitmap(side,side,96,96,PixelFormats.Pbgra32);
            bitmap.Render(drawing);
            var encoder=new PngBitmapEncoder();
            encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using(var stream=new MemoryStream()) { encoder.Save(stream); return stream.ToArray(); }
        }
        static void BrandIcon(string path)
        {
            WriteIcon(path,IconPart);
        }

        // Draw the same catalog items on enamel plates. Windows title bars
        // need sturdier strokes than a scaled-down model and its floor shadow.
        static void ItemIcon(string source,string destination)
        {
            var id=Path.GetFileNameWithoutExtension(source);
            if(id!="005c9ef0" && id!="008b7720") throw new InvalidDataException("Unknown launcher item.");
            var image=new BitmapImage();
            using(var stream=File.OpenRead(source))
            {
                image.BeginInit();
                image.CacheOption=BitmapCacheOption.OnLoad;
                image.StreamSource=stream;
                image.EndInit();
            }
            if(image.PixelWidth!=256 || image.PixelHeight!=256) throw new InvalidDataException("Expected 256 px item.");
            image.Freeze();
            WriteIcon(destination,side=>ItemBadge(side,image,id=="005c9ef0"));
        }

        static Color Tone(string hex) { return ((SolidColorBrush)Ink.Brush(hex)).Color; }
        static LinearGradientBrush Metal(string high,string mid,string low)
        {
            var result=new LinearGradientBrush(Tone(high),Tone(low),74);
            result.GradientStops.Add(new GradientStop(Tone(mid),.54));
            return result;
        }

        static byte[] ItemBadge(int side,BitmapImage image,bool sword)
        {
            var visual=new DrawingVisual();
            RenderOptions.SetBitmapScalingMode(visual,BitmapScalingMode.HighQuality);
            bool small=side<=64;
            using(var c=visual.RenderOpen())
            {
                c.PushTransform(new ScaleTransform(side/256.0,side/256.0));
                Brush edge=Ink.Brush(sword ? "#122034" : "#361411");
                var rim=sword ? Metal("#F1F7FF","#89A8CB","#517094") : Metal("#FFE7A9","#EF9C54","#9B4321");
                var field=new RadialGradientBrush(Tone(sword ? "#EEF6FF" : "#FFF0C2"),Tone(sword ? "#111F32" : "#301112"))
                { GradientOrigin=new Point(.43,.31),Center=new Point(.5,.45),RadiusX=.71,RadiusY=.71 };
                field.GradientStops.Add(new GradientStop(Tone(sword ? "#91B2D1" : "#E69749"),.52));
                bool simple=side<48;
                var outer=new Rect(8,8,240,240);
                c.DrawRoundedRectangle(simple ? (Brush)field : rim,new Pen(edge,simple ? 12 : 6),outer,51,51);
                if(!simple)
                {
                    c.DrawRoundedRectangle(field,new Pen(edge,4),new Rect(16,16,224,224),44,44);
                    c.DrawRoundedRectangle(null,new Pen(Ink.Brush("#99FFFFFF"),2),new Rect(20,20,216,216),40,40);
                }
                c.PushTransform(new TranslateTransform(sword ? 128 : 119,sword ? 128 : 138));
                if(small)
                {
                    c.PushTransform(new RotateTransform(sword ? 43 : 39));
                    c.PushTransform(new ScaleTransform(1,sword ? 0.93 : 0.89));
                    Miniature(c,sword,side);
                    c.Pop(); c.Pop();
                }
                else
                {
                    c.PushTransform(new RotateTransform(sword ? 43 : 39));
                    c.PushTransform(new ScaleTransform(sword ? 1.38 : 1.31,sword ? 1.06 : 1.15));
                    c.PushTransform(new RotateTransform(-20));
                    c.PushTransform(new TranslateTransform(sword ? -133 : -123,sword ? -115 : -130));
                    // The inventory renders include a reflection on the floor.
                    // Keep the blade and grip inside the icon's own silhouette.
                    if(sword)
                    {
                        // Finish the point where the original meets its reflection.
                        c.DrawGeometry(Ink.Brush("#453F32"),null,Geometry.Parse("M89,209 L105,209 92,225 Z"));
                        c.DrawGeometry(Ink.Brush("#747982"),null,Geometry.Parse("M89,209 L97,209 92,225 Z"));
                    }
                    c.PushClip(Geometry.Parse(sword
                        ? "M75,0 H190 V125 H145 L116,182 105,210 H75 Z"
                        : "M80,25 H193 V108 H141 L115,166 98,213 H80 Z"));
                    c.DrawImage(image,new Rect(0,0,256,256));
                    c.Pop(); c.Pop(); c.Pop(); c.Pop(); c.Pop();
                }
                c.Pop(); c.Pop();
            }
            var bitmap=new RenderTargetBitmap(side,side,96,96,PixelFormats.Pbgra32);
            bitmap.Render(visual);
            var encoder=new PngBitmapEncoder();
            encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using(var stream=new MemoryStream()) { encoder.Save(stream); return stream.ToArray(); }
        }

        static void Miniature(DrawingContext c,bool sword,int side)
        {
            bool tiny=side<=20;
            Brush ink=Ink.Brush(sword ? "#081523" : "#2F1007");
            if(sword)
            {
                c.DrawGeometry(ink,null,Geometry.Parse("M-19,-17 L19,-17 19,97 0,125 -19,97 Z"));
                c.DrawGeometry(Ink.Brush("#F2FCFF"),null,Geometry.Parse("M-9,-6 L1,-6 0,105 -9,94 Z"));
                c.DrawRoundedRectangle(ink,null,new Rect(-12,-106,24,88),5,5);
                c.DrawGeometry(ink,null,Geometry.Parse("M-20,-115 L0,-129 20,-115 14,-94 -14,-94 Z"));
                c.DrawGeometry(ink,null,Geometry.Parse("M-68,-43 L-37,-36 -14,-39 0,-50 14,-39 37,-36 68,-43 63,-18 20,-20 0,-5 -20,-20 -63,-18 Z"));
                if(!tiny)
                {
                    c.DrawEllipse(Ink.Brush("#FFCE78"),null,new Point(0,-28),10,10);
                    if(side>=32)
                    {
                        c.DrawGeometry(Metal("#D6F2FF","#8FAFC9","#395881"),null,Geometry.Parse("M0,-6 L10,-8 10,94 0,106 Z"));
                        c.DrawRectangle(Ink.Brush("#AF956C"),null,new Rect(-8,-90,16,7));
                        c.DrawRectangle(Ink.Brush("#AF956C"),null,new Rect(-8,-60,16,7));
                    }
                }
            }
            else
            {
                var rod=new Pen(ink,tiny ? 24 : 19) { StartLineCap=PenLineCap.Round,EndLineCap=PenLineCap.Round };
                c.DrawLine(rod,new Point(0,-108),new Point(0,112));
                c.DrawGeometry(null,new Pen(ink,tiny ? 22 : 18),Geometry.Parse("M-57,-82 Q-49,-10 0,-10 Q49,-10 57,-82"));
                c.DrawEllipse(Ink.Brush("#FFDA65"),new Pen(ink,tiny ? 21 : 16),new Point(0,-87),58,24);
                c.DrawLine(new Pen(ink,13),new Point(0,-111),new Point(0,-62));
                if(!tiny)
                {
                    c.DrawEllipse(Ink.Brush("#AB300E"),null,new Point(0,-9),13,13);
                    if(side>=40)
                    {
                        c.DrawEllipse(null,new Pen(Ink.Brush("#CD4916"),6),new Point(0,-87),58,24);
                        c.DrawLine(new Pen(Ink.Brush("#9C4A22"),6),new Point(-2,6),new Point(-2,105));
                    }
                }
            }
        }

        static void WriteIcon(string path,Func<int,byte[]> render)
        {
            int[] sizes={16,20,24,32,40,48,64,96,128,256};
            var parts=sizes.Select(render).ToArray();
            using(var file=new BinaryWriter(new FileStream(path,FileMode.CreateNew,FileAccess.Write)))
            {
                file.Write((ushort)0); file.Write((ushort)1); file.Write((ushort)sizes.Length);
                int pos=6+sizes.Length*16;
                for(int i=0;i<sizes.Length;i++)
                {
                    file.Write((byte)sizes[i]); file.Write((byte)sizes[i]); file.Write((ushort)0);
                    file.Write((ushort)1); file.Write((ushort)32);
                    file.Write(parts[i].Length); file.Write(pos);
                    pos+=parts[i].Length;
                }
                foreach(var part in parts) file.Write(part);
            }
        }
    }
}
