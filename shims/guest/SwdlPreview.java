import java.io.*;
import java.lang.reflect.*;
import java.util.Vector;

/** Isolated SWDL metadata provider. No writer, updater or pass-through delegate. */
public final class SwdlPreview extends Thread implements InvocationHandler {
    private static SwdlPreview instance;
    private final Vector queue = new Vector();
    private final Object[] handlers = new Object[4];
    private final String[] kinds = {"DeviceInfo","Progress","Logging","Selection"};
    private final String[] release = new String[6];
    private final String[][] components = new String[6][];
    private int[] media;
    private int selected;
    private boolean audi;
    private Object target;
    private static final Class I = Integer.TYPE;
    private static Integer num(int i) {return new Integer(i);}
    private static Object get(Object o,String n) throws Exception {
        Method m=o.getClass().getMethod(n,new Class[0]);
        m.setAccessible(true);
        return m.invoke(o,new Object[0]);
    }
    private void load() throws Exception {
        DataInputStream in=new DataInputStream(new FileInputStream("/labmedia/native"));
        try {
            media=new int[in.readUnsignedByte()];
            for(int i=0;i<media.length;i++) {
                int id=media[i]=in.readUnsignedByte();
                release[id]=in.readUTF();
                components[id]=new String[in.readUnsignedShort()];
                for(int j=0;j<components[id].length;j++) components[id][j]=in.readUTF();
            }
        } finally {in.close();}
    }
    public static synchronized void attach(Object manager) throws Exception {
        if(instance!=null)return;
        SwdlPreview p=new SwdlPreview();
        p.load();
        p.audi=manager!=null;
        p.target=manager;
        if(p.audi)p.bind();
        instance=p;
        p.start();
    }
    private void bind() throws Exception {
        for(int i=0;i<4;i++) {
            String kind=kinds[i];
            Class api=Class.forName("org.dsi.ifc.swdl".concat(kind.toLowerCase()).concat(".DSISwdl").concat(kind));
            Object proxy=Proxy.newProxyInstance(api.getClassLoader(),new Class[]{api},this);
            if(audi) {
                handlers[i]=get(target,"get".concat(kind).concat("DSIHandler"));
                target.getClass().getMethod("setSwdl".concat(kind).concat("DSI"),new Class[]{api}).invoke(target,new Object[]{proxy});
            } else {
                handlers[i]=target;
                Field f=target.getClass().getDeclaredField("dsiSwdl".concat(kind));
                f.setAccessible(true); f.set(target,proxy);
            }
        }
        System.out.println("PREVIEW-BOUND");
    }
    private void vw() throws Exception {
        Class provider=Class.forName("de.vw.mib.asl.internal.impl.system.SystemServicesProvider");
        Field f=provider.getDeclaredField("systemServices");
        f.setAccessible(true);
        Object dispatcher=get(f.get(null),"getEventDispatcher");
        Method getTarget=dispatcher.getClass().getMethod("getTarget",new Class[]{I});
        getTarget.setAccessible(true);
        for(int i=0;target==null;i++){
            target=getTarget.invoke(dispatcher,new Object[]{num(0x129da2)});
            if(i==0)System.out.println("PREVIEW-WAIT");
            if(target==null) Thread.sleep(200);
        }
        System.out.println("PREVIEW-TARGET ".concat(target.getClass().getName()));
        bind();
    }
    private void respond(int i,String method,Object[] args) throws Exception {
        Object h=handlers[i];
        String n=audi?method:"dsiSwdl".concat(kinds[i]).concat(method.substring(0,1).toUpperCase()).concat(method.substring(1));
        Method[] methods=h.getClass().getMethods();
        for(int j=0;j<methods.length;j++) if(methods[j].getName().equals(n) && methods[j].getParameterTypes().length==args.length) {
            methods[j].setAccessible(true);
            methods[j].invoke(h,args);
            System.out.println("PREVIEW-REPLY ".concat(n));
            return;
        }
        throw new NoSuchMethodException(n);
    }
    private void sources() throws Exception {
        int mask=0;
        for(int i=0;i<media.length;i++)mask|=1<<(media[i]-1);
        respond(3,"getMedia",new Object[]{media});
        respond(3,"updateAvailableMedia",new Object[]{new Byte((byte)mask),num(1)});
    }
    private void handle(String name,Object[] args) throws Exception {
        if(name.equals("getMedia"))sources();
        else if(name.equals("setMedium")){
            selected=((Integer)args[0]).intValue();
            String r=selected>=3 && selected<=5?release[selected]:null;
            respond(3,name,new Object[]{num(r==null?8:1),"",r==null?new String[0]:new String[]{r}});
        } else if(name.equals("setRelease") && selected>=3 && selected<=5 && release[selected]!=null)
            respond(3,name,new Object[]{num(1),release[selected]});
        else if(name.equals("getUserDefinedAllowed"))respond(3,name,new Object[]{Boolean.TRUE});
        else if(name.equals("abortSetMedium")||name.equals("abortSetRelease"))respond(3,name,new Object[0]);
        else if(name.equals("getDevices")){
            String[] list=selected>=3 && selected<=5?components[selected]:null;
            if(list==null)list=new String[0];
            // VW selection rejects NOT_INITIALIZED and logs a device error.
            // UPDATEAMOUT_NOT_AVAILABLE (4) carries no eligibility claim.
            // Audi renders its unknown state directly as [?].
            int[] states=new int[list.length];
            if(!audi)for(int i=0;i<states.length;i++)states[i]=4;
            respond(0,name,new Object[]{list,states});
        }
    }
    public void run(){
        try {
            if(!audi)vw();
            Thread.sleep(300);
            sources();
            if(!audi){
                // Announce SWDL_DOMAIN_AVAILABLE only after the workshop
                // target can consume source events. Early taps otherwise hang.
                Class asl=Class.forName("de.vw.mib.asl.framework.internal.framework.AbstractASLTarget");
                Method write=asl.getDeclaredMethod("writeIntegerToDatapool",new Class[]{I,I});
                write.setAccessible(true);
                write.invoke(null,new Object[]{num(1698),num(1)});
            }
            System.out.println("PREVIEW-READY");
        } catch(Throwable e){failure(e);return;}
        while(true) {
            try {
                Object[] req;
                synchronized(queue){
                    while(queue.size()==0)queue.wait();
                    req=(Object[])queue.elementAt(0);queue.removeElementAt(0);
                }
                Thread.sleep(100);
                handle((String)req[0],(Object[])req[1]);
            } catch(Throwable e){failure(e);}
        }
    }
    private static void failure(Throwable e){
        if(e instanceof InvocationTargetException)e=((InvocationTargetException)e).getTargetException();
        System.out.println("PREVIEW-ERROR ".concat(e.toString()));e.printStackTrace();
    }
    public Object invoke(Object p,Method m,Object[] args){
        String n=m.getName();
        if(n.equals("hashCode"))return num(System.identityHashCode(p));
        if(n.equals("equals"))return p==args[0]?Boolean.TRUE:Boolean.FALSE;
        if(n.equals("toString"))return "Preview";
        System.out.println("PREVIEW-REQUEST ".concat(n).concat(args!=null && args.length>0?String.valueOf(args[0]):""));
        synchronized(queue){queue.addElement(new Object[]{n,args});queue.notify();}
        return null;
    }
}
