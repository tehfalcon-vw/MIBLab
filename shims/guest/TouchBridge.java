import java.io.File;
import java.io.FileInputStream;
import java.lang.reflect.Field;
import java.lang.reflect.Method;

/** One completed mouse gesture at a time, in top-down framebuffer pixels.
 * J9 Foundation 1.1. The original gesture dispatcher and widgets do hit testing. */
public final class TouchBridge extends Thread {
    private Method submit;
    private Object dispatcher;
    private int press, drag, click, release;
    private final File request = new File("/tmp/miblab.touch");

    private void connect() throws Exception {
        Class service = Class.forName("de.vw.mib.input.internal.ServiceManager");
        Field field = service.getDeclaredField("gestureEventDispatcher");
        field.setAccessible(true);
        dispatcher = field.get(null);
        if (dispatcher == null) throw new IllegalStateException("Touch dispatcher unavailable");
        Class i = Integer.TYPE;
        submit = field.getType().getMethod("createAndSubmitTouchEvent", new Class[]{i,i,i,i,i,i,i});
        Class event = Class.forName("de.vw.mib.event.TouchEvent");
        press = event.getField("PRESS").getInt(null);
        drag = event.getField("DRAG").getInt(null);
        click = event.getField("CLICK").getInt(null);
        release = event.getField("RELEASE").getInt(null);
    }

    private void event(int type, int x, int y, int a, int b) throws Exception {
        submit.invoke(dispatcher, new Object[]{new Integer(type),new Integer(x),new Integer(y),
            new Integer(0),new Integer(a),new Integer(b),new Integer((int)System.currentTimeMillis())});
    }

    private void gesture() throws Exception {
        FileInputStream in = new FileInputStream("/tmp/miblab.coords");
        int[] p = new int[4];
        try {
            for (int k=0; k<4; k++) {
                int hi=in.read(), lo=in.read();
                if (hi<0 || lo<0) throw new IllegalArgumentException("Incomplete gesture");
                p[k]=hi*256+lo;
            }
        } finally { in.close(); }
        if (dispatcher == null) connect();
        boolean hold = (p[0] & 0x8000) != 0;
        p[0] &= 0x7fff;
        int x=p[0], y=p[1], dx=p[2]-x, dy=p[3]-y;
        System.out.println("LAB-TOUCH ".concat(Integer.toString(x)).concat(",").concat(Integer.toString(y)));
        event(press,x,y,0,0);
        try {
            if (hold) {
                Thread.sleep(750);
            } else if (dx==0 && dy==0) {
                Thread.sleep(45);
                event(click,x,y,1,0);
            } else {
                int steps=Math.min(20,Math.max(2,Math.max(Math.abs(dx),Math.abs(dy))/16));
                for (int k=1; k<=steps; k++) {
                    Thread.sleep(18);
                    int nx=p[0]+dx*k/steps, ny=p[1]+dy*k/steps;
                    event(drag,nx,ny,nx-x,ny-y);
                    x=nx; y=ny;
                }
            }
        } finally { event(release,x,y,0,0); }
    }

    // ServiceModeActivity and TestModeActivity wait for post-startup
    // domain 1681. TestMode also reads the bench availability flag 1701.
    private static void serviceReady() throws Exception {
        Class c = Class.forName("de.vw.mib.asl.framework.internal.framework.AbstractASLTarget");
        Method status = c.getDeclaredMethod("writeIntegerToDatapool",
            new Class[]{Integer.TYPE, Integer.TYPE});
        status.setAccessible(true);
        status.invoke(null, new Object[]{new Integer(1681), new Integer(1)});
        Class.forName("SwdlPreview").getMethod("attach",new Class[]{Class.forName("java.lang.Object")}).invoke(null,new Object[]{null});
        Method available = c.getDeclaredMethod("writeBooleanToDatapool",
            new Class[]{Integer.TYPE, Boolean.TYPE});
        available.setAccessible(true);
        available.invoke(null, new Object[]{new Integer(1701), Boolean.TRUE});
        System.out.println("LAB-SERVICE-READY");
    }

    public void run() {
        System.out.println("LAB-TOUCH-LISTEN");
        try {
            File service = new File("/tmp/lab.service");
            while (true) {
                Thread.sleep(50);
                if (service.exists()) {
                    try { serviceReady(); Class.forName("GemStore").getMethod("attach", new Class[0]).invoke(null, new Object[0]); }
                    catch (Throwable e) { e.printStackTrace(); }
                    service.delete();
                }
                if (!request.exists()) continue;
                try { gesture(); }
                catch (Throwable t) { System.out.println("LAB-TOUCH-ERROR"); t.printStackTrace(); }
                if (!request.delete()) throw new IllegalStateException("Touch file removal failed");
            }
        } catch (Throwable t) { t.printStackTrace(); }
    }
}
