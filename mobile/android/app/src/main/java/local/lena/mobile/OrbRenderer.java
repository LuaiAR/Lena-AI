package local.lena.mobile;

import android.graphics.*;
import static java.lang.Math.*;

/** All distances are relative to a 300 unit diameter. No bitmap or network assets. */
public final class OrbRenderer {
    private final Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path line = new Path(), disk = new Path();
    private final RectF arc = new RectF();
    private final int cool, warm;
    private final Shader glass, halo, edge, sheen, flow, opposite, heart, flare;
    private static final int ICE=0xffe4ffff;
    private static final float TAU=(float)(2*PI);

    private Shader radial(float x,float y,float r,int[] colors,float... stops){
        return new RadialGradient(x,y,r,colors,stops,Shader.TileMode.CLAMP);
    }
    private static int fade(int c,int alpha){return (c&0xffffff)|(alpha<<24);}

    public OrbRenderer(int cool,int warm){
        this.cool=cool;
        this.warm=warm;
        disk.addCircle(0,0,100,Path.Direction.CW);
        halo=radial(0,0,150,new int[]{0,fade(warm,68),fade(cool,26),0},0,.64f,.77f,1);
        glass=radial(-9,-12,117,new int[]{0xff080f32,0xff101144,0xff181556,0xff070c28,0xff020616},
                0,.42f,.7f,.89f,1);
        edge=radial(0,0,100,new int[]{0,fade(cool,22),fade(warm,72),fade(cool,172),ICE},
                .60f,.80f,.94f,.989f,1);
        sheen=radial(-36,-79,83,new int[]{0x55ffffff,0x214ccaff,0},0,.34f,1);
        flow=new LinearGradient(-92,18,87,-6,new int[]{cool,cool,warm,ICE,cool},
                new float[]{0,.26f,.56f,.81f,1},Shader.TileMode.CLAMP);
        opposite=new LinearGradient(-95,0,96,0,new int[]{warm,ICE,cool,0xff5863ff,warm},
                new float[]{0,.23f,.43f,.72f,1},Shader.TileMode.CLAMP);
        heart=radial(0,0,46,new int[]{0xddffffff,fade(cool,138),fade(warm,55),0},0,.18f,.49f,1);
        flare=radial(0,0,1,new int[]{ICE,fade(cool,155),0},0,.18f,1);
    }
    private void ink(int color,Shader shader,int alpha,float width){
        p.setColor(color);
        p.setShader(shader);
        p.setAlpha(alpha);
        p.setStyle(width==0?Paint.Style.FILL:Paint.Style.STROKE);
        p.setStrokeWidth(width);
        p.setStrokeCap(Paint.Cap.ROUND);
    }
    private void disk(Canvas c,Shader shader,float r,int opacity){
        ink(ICE,shader,opacity,0);
        c.drawCircle(0,0,r,p);
    }
    private void spark(Canvas c,float x,float y,float r){
        c.save();
        c.translate(x,y);
        c.scale(r,r);
        disk(c,flare,1,255);
        ink(ICE,null,255,0);
        c.drawCircle(0,0,.19f,p);
        c.restore();
    }
    private void orbit(Canvas c,float r,float start,float length,int color,int opacity,float width){
        arc.set(-r,-r,r,r);
        ink(color,null,opacity,width);
        c.drawArc(arc,start,length,false,p);
    }
    // Closely spaced cubic contours give each ribbon a bright folded edge.
    private void ribbon(Canvas c,float t,float amp,boolean reverse,float diameter){
        c.save();
        if(reverse)c.scale(-1,-1);
        Shader shade=reverse?opposite:flow;
        float sway=(float)sin(t)*(13+amp*13);
        float lift=(float)cos(t)*13;
        float a=reverse?14:-12;
        c.rotate(a+lift*.65f);
        for(int i=-7;i<=21;i++){
            float u=max(i,0)/21f, v=u*u;
            float mid=(reverse?5:-5)+sway*.70f+u*(23+lift);
            line.rewind();
            line.moveTo(-107,16+25*u);
            line.cubicTo(-83,-85+lift+60*u,-57,mid-51+74*v,0,mid);
            line.cubicTo(39,mid+36-98*v,75,71-112*u+sway,107,-29+24*u);
            if(i<0)ink(ICE,shade,10+60/(-i),2.5f-i*2.8f);
            else if(i==0)ink(ICE,shade,255,2.3f);
            else ink(ICE,shade,205-i*6,diameter<420?.90f:.68f);
            c.drawPath(line,p);
        }
        c.restore();
    }
    public void draw(Canvas c,float diameter,float phase,float level,boolean busy){
        float t=TAU*phase;
        float wave=(float)sin(4*t);
        c.save();
        c.translate(diameter/2,diameter/2);
        c.scale(diameter/300,diameter/300);
        disk(c,halo,150,205+(int)(wave*18+level*30));
        orbit(c,117,0,360,cool,54,.5f);
        for(int i=0;i<72;i++){
            double a=i*PI/36;
            float dx=(float)cos(a),dy=(float)sin(a);
            float pulse=(float)abs(sin(3*a+8*t));
            float r=123+(i%6==0?4:1)+level*(4+8*pulse);
            ink(i%6==0?ICE:cool,null,i%6==0?153:76,.8f);
            c.drawLine(dx*122,dy*122,dx*r,dy*r,p);
        }
        float spin=phase*(busy?2160:360);
        for(int i=0;i<3;i++){
            float start=spin+120*i;
            orbit(c,117,start,42,cool,94,1.4f);
            orbit(c,117,start+36,14,ICE,216,1.2f);
            double rad=toRadians(start+50);
            spark(c,(float)cos(rad)*117,(float)sin(rad)*117,6.7f);
            orbit(c,110,-spin+120*i,69,warm,150,.9f);
        }
        float s=1+.018f*wave+.062f*level;
        c.scale(s,s);
        disk(c,glass,100,255);
        c.save();
        c.clipPath(disk);
        c.rotate(-18);
        for(int i=0;i<54;i++){
            double a=i*2.4+t;
            float r=(float)sqrt((i+.5)/54)*97;
            ink(ICE,null,(int)(105+76*sin(5*t+i)),0);
            c.drawCircle(r*(float)cos(a),r*(float)sin(a),i%6==0?.91f:.46f,p);
        }
        ribbon(c,3*t+2.5f,level,true,diameter);
        ribbon(c,3*t,level,false,diameter);
        disk(c,heart,46,184+(int)(26*wave+44*level));
        disk(c,sheen,100,220);
        disk(c,edge,100,255);
        c.restore();
        ink(ICE,flow,235,1.3f);
        c.drawCircle(0,0,100,p);
        orbit(c,99,-157,47,ICE,232,1.15f);
        orbit(c,99,22,34,ICE,180,1);
        spark(c,-71,-69,10);
        c.restore();
    }
}
