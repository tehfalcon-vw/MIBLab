import java.io.*;
import java.lang.reflect.*;
import java.util.Hashtable;

/** Local DSI endpoint only for GEM. Leave other persistence clients alone. */
public final class GemStore extends Thread implements InvocationHandler {
    private static GemStore instance;
    private String[] rows;
    private String modeKey;
    // Namespace reserved for the lab ESD. Read the inspected component rows
    // only through the live GEM preference, including after a profile restart.
    private synchronized String row(long key) throws IOException {
        if (rows == null) {
            DataInputStream in = new DataInputStream(new FileInputStream("/labmedia/rows"));
            try {
                modeKey = in.readUTF();
                String[] lines = new String[in.readUnsignedShort()];
                for (int i=0; i<lines.length; ++i) lines[i] = in.readUTF();
                rows = lines;
            } finally { in.close(); }
        }
        if (key < 1 || key > rows.length) return "";
        return exchange(modeKey,0,null) == 1 ? rows[(int)key-1] : "Manual mode off";
    }
    private final Hashtable values = new Hashtable();
    private Object listener, delegate, endpoint;
    private final File root = new File("/mnt/persist/apps").isDirectory()
        ? new File("/mnt/persist/var/fw/gem") : null;

    public static synchronized void attach() {
        if (instance == null) {
            instance = new GemStore();
            instance.start();
        }
    }

    public void run() {
        try {
            Class eis = Class.forName("de.audi.gem.access.EngineeringInfoService");
            Class api = Class.forName("org.dsi.ifc.persistence.DSIPersistence");
            Field current = eis.getDeclaredField("_instance");
            current.setAccessible(true);
            if (root != null) root.mkdirs();
            System.out.println("GEM-STORE ".concat(root == null ? "volatile" : root.getPath()));
            while (true) {
                Thread.sleep(150);
                Object service = current.get(null);
                if (service == null) continue;
                Object access = eis.getMethod("getPersistenceAccessor", new Class[0]).invoke(service,new Object[0]);
                if (access == null) continue;
                Object old = access.getClass().getMethod("getPersistence",new Class[0]).invoke(access,new Object[0]);
                if (old == endpoint && endpoint != null) continue;
                listener = eis.getMethod("getPersistenceListener",new Class[0]).invoke(service,new Object[0]);
                if (listener == null) continue;
                delegate = old;
                endpoint = Proxy.newProxyInstance(api.getClassLoader(),new Class[]{api},this);
                eis.getMethod("setPersistence",new Class[]{api}).invoke(service,new Object[]{endpoint});
                System.out.println("GEM-BOUND");
            }
        } catch (Throwable e) { System.out.println("GEM-BIND-ERROR"); e.printStackTrace(); }
    }

    private static int initial(int ns, long k) {
        // VW_Engineering and Harman Swdl_prod manual mode.
        if ((ns == 0x01c100e7 && k == 503) || (ns == 30 && k == 1966081)) return 0;
        // AnalogTuner_Asia, AnalogTuner_VW_V31
        if (ns == 0x02c80122) {
            if (k >= 6 && k <= 8) return 0;
            if (k == 14) return 3;
            if (k == 28) return 73;
        }
        // VW_Debugging_MLP and EsoTraceScopes_prod level sliders (-2..2).
        if (ns == 0x01c100e7 && k >= 200 && k <= 217) return 0;
        if (ns == 2000 && k >= 200 && k <= 224) return 0;
        // Navigation display preferences and tuner announcement filters.
        if (ns == 0x01c500e6 && (k == 57 || k == 58 || k == 63 || k == 64 ||
                k == 143 || k == 166 || k == 186)) return 0;
        if (ns == 31 && k >= 0x1f0002 && k <= 0x1f0015) return 0;
        // Audio_DelayLines_prod and GNLog_ExtMedia_prod
        if (ns == 11 && ((k >= 0xb0026 && k <= 0xb0029) || k == 0xb003f || k == 0xb0040)) return 0;
        if (ns == 25 && k == 0x190001) return 0;
        return -1;
    }

    private synchronized int exchange(String id, int fallback, Integer update) throws IOException {
        File file = root == null ? null : new File(root,id);
        Integer value = (Integer)values.get(id);
        if (update != null) {
            if (file != null) {
                File tmp = new File(root,id.concat(".tmp"));
                DataOutputStream out = new DataOutputStream(new FileOutputStream(tmp));
                try { out.writeInt(update.intValue()); } finally { out.close(); }
                if (!tmp.renameTo(file)) throw new IOException("GEM rename failed");
            }
            value = update;
            System.out.println("GEM-WRITE ".concat(id).concat("=").concat(value.toString()));
        } else if (value == null) {
            value = new Integer(fallback);
            if (file != null && file.isFile()) {
                DataInputStream in = new DataInputStream(new FileInputStream(file));
                try { value = new Integer(in.readInt()); } finally { in.close(); }
                System.out.println("GEM-RESTORE ".concat(id).concat("=").concat(value.toString()));
            }
        }
        values.put(id,value);
        return value.intValue();
    }

    public Object invoke(Object obj, Method method, Object[] args) throws Throwable {
        String name = method.getName();
        if ("hashCode".equals(name)) return new Integer(System.identityHashCode(obj));
        if ("equals".equals(name)) return obj == args[0] ? Boolean.TRUE : Boolean.FALSE;
        if ("toString".equals(name)) return "GemStore";
        if ("readString".equals(name) && ((Integer)args[0]).intValue() == 0x4c4142) {
            String value = row(((Long)args[1]).longValue());
            Object target = listener;
            target.getClass().getMethod("readString",new Class[]{Integer.TYPE,Long.TYPE,Class.forName("java.lang.String"),Integer.TYPE})
                .invoke(target,new Object[]{args[0],args[1],value,new Integer(0)});
            return null;
        }
        boolean write = "writeInt".equals(name);
        if (write || "readInt".equals(name)) {
            int ns = ((Integer)args[0]).intValue();
            long key = ((Long)args[1]).longValue();
            int fallback = initial(ns,key);
            if (fallback >= 0) {
                String id = Integer.toHexString(ns).concat("-").concat(Long.toHexString(key));
                int v = exchange(id,fallback,write ? (Integer)args[2] : null);
                Object target = listener;
                Class c = target.getClass();
                Integer ok = new Integer(0);
                if (write) c.getMethod("writeInt",new Class[]{Integer.TYPE,Long.TYPE,Integer.TYPE})
                    .invoke(target,new Object[]{args[0],args[1],ok});
                c.getMethod("readInt",new Class[]{Integer.TYPE,Long.TYPE,Integer.TYPE,Integer.TYPE})
                    .invoke(target,new Object[]{args[0],args[1],new Integer(v),ok});
                return null;
            }
        }
        if (delegate == null) return null;
        try { return method.invoke(delegate,args); }
        catch (InvocationTargetException e) { throw e.getTargetException(); }
    }
}
