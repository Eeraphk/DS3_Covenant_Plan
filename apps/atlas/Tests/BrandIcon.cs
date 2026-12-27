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
            int[] sizes={16,20,24,32,40,48,64,96,128,256};
            var parts=sizes.Select(IconPart).ToArray();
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
