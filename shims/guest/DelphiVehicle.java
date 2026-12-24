import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.Properties;

/** Common VW bench unit master, absent when the vehicle bus is disconnected. */
@SuppressWarnings({"rawtypes","unchecked"})
public final class DelphiVehicle extends Thread implements InvocationHandler {
    private static final String DSI = "org.dsi.ifc.cartimeunitslanguage.";
    private static final String[] UNITS = {"DistanceUnit", "SpeedUnit", "TemperatureUnit",
        "PressureUnit", "VolumeUnit", "ConsumptionPetrolUnit"};
    // Values are DSI enums, not the ASL menu indices. Defaults use NAR units.
    private static final int[] DEFAULTS = {1, 1, 1, 1, 4, 4};
    private final Properties values = new Properties();
    private File file;
    private int country = -1;
    private static int diagnostic(String name, int index) throws Exception {
        File f = new File("/labmedia", name);
        if (!f.isFile()) return -1;
        FileInputStream in = new FileInputStream(f);
        try {
            for (int i=0;i<index;i++) in.read();
            return in.read();
        } finally { in.close(); }
    }

    // ASLSystemPropertyManager constants checked on all three VW trains.
    // AslTargetSystemUnits ignores updateClockViewOptions on these builds.
    private static void publish(Method method, int id, Object value) throws Exception {
        method.invoke(null, new Object[]{new Integer(id),value});
        System.out.println("LAB-ASL ".concat(Integer.toString(id)).concat("=").concat(value.toString()));
    }

    private void equipment() throws Exception {
        Class api = Class.forName("de.vw.mib.asl.framework.internal.framework.AbstractASLTarget");
        Method flag = api.getDeclaredMethod("writeBooleanToDatapool",new Class[]{Integer.TYPE,Boolean.TYPE});
        Method number = api.getDeclaredMethod("writeIntegerToDatapool",new Class[]{Integer.TYPE,Integer.TYPE});
        flag.setAccessible(true);
        number.setAccessible(true);
        int radio = diagnostic("coding",24);
        int active = diagnostic("adaptation",16);
        if (radio >= 0 || active >= 0) {
            boolean wifi = radio >= 0 && (radio & 8) != 0 && (active == -1 || active == 1);
            publish(flag,1671,Boolean.valueOf(wifi));
        }
        int dst = diagnostic("adaptation",14);
        if (dst >= 0 && dst <= 3) {
            publish(flag,1649,Boolean.valueOf(dst >= 2));
            publish(flag,1696,Boolean.valueOf(dst != 0));
            publish(flag,1697,Boolean.valueOf(dst == 1));
        }
        if (dst >= 0 || country == 2 || country == 6 || country == 8) {
            // Show date/time formats even on a unit without a manual DST switch.
            publish(flag,1656,Boolean.TRUE);
            publish(flag,1657,Boolean.TRUE);
        }
        if (country == 2 || country == 6 || country == 8) {
            publish(number,1601,new Integer(country == 2 ? 2 : country == 6 ? 1 : 0));
            publish(number,1643,new Integer(country == 2 ? 0 : 1));
        }
        if (new File("/mnt/sd1").isDirectory()) publish(flag,1688,Boolean.TRUE);
        if (new File("/mnt/sd2").isDirectory()) {
            publish(flag,1690,Boolean.TRUE);
            publish(flag,1686,Boolean.TRUE);
        }
    }
    private Object target, original, events;

    private static Object call(Object obj, String name) throws Exception {
        Method method = obj.getClass().getMethod(name, new Class[0]);
        method.setAccessible(true);
        return method.invoke(obj, new Object[0]);
    }

    private void findUnits() throws Exception {
        Class provider = Class.forName("de.vw.mib.asl.internal.impl.system.SystemServicesProvider");
        Field services = provider.getDeclaredField("systemServices");
        services.setAccessible(true);
        for (int n=0; n<1200; n++) {
            Thread.sleep(200);
            Object system = services.get(null);
            if (system == null) continue;
            Object dispatcher = call(system, "getEventDispatcher");
            events = dispatcher;
            if (dispatcher == null) continue;
            Method get = dispatcher.getClass().getMethod("getTarget", new Class[]{Integer.TYPE});
            get.setAccessible(true);
            // AslTargetSystemUnits.getDefaultTargetId returns 0x15e7.
            target = get.invoke(dispatcher, new Object[]{new Integer(5607)});
            if (target == null) continue;
            Field bus = target.getClass().getDeclaredField("dsiCarTimeUnits");
            bus.setAccessible(true);
            original = bus.get(target);
            if (original == null) continue;
            Thread.sleep(1000);
            Class api = bus.getType();
            bus.set(target, Proxy.newProxyInstance(api.getClassLoader(), new Class[]{api}, this));
            return;
        }
        throw new IllegalStateException("No system units target");
    }

    private static boolean valid(int i, int v) {
        if (i < 3) return v == 0 || v == 1;
        if (i == 3) return v >= 0 && v <= 2;
        if (i == 4) return v >= 2 && v <= 4;
        return v == 0 || v == 1 || v == 3 || v == 4;
    }

    private void unitsReady() throws Exception {
        Class view = Class.forName(DSI.concat("UnitmasterViewOptions"));
        Object options = view.newInstance();
        Field[] fields = view.getFields();
        for (int k=0;k<fields.length;k++) {
            Field f = fields[k];
            if (!f.getType().getName().equals("org.dsi.ifc.global.CarViewOption")) continue;
            Object option = f.getType().newInstance();
            for (int j=0;j<UNITS.length;j++)
                if (UNITS[j].equalsIgnoreCase(f.getName())) f.getType().getField("state").setInt(option, 2);
            f.set(options, option);
        }
        Method ready = target.getClass().getMethod("updateUnitmasterViewOptions", new Class[]{view,Integer.TYPE});
        ready.invoke(target,new Object[]{options,new Integer(1)});
        for (int i=0;i<UNITS.length;i++) {
            String key = UNITS[i];
            int v = DEFAULTS[i];
            if (country == 6 || country == 8) {
                // CarConstants order follows UNITS above. Metric volume is 2 (liters).
                v = i == 4 ? 2 : i == 5 && country == 6 ? 1 : 0;
            }
            try {
                int saved = Integer.parseInt(values.getProperty(key));
                if (valid(i,saved)) v = saved;
            } catch (NumberFormatException absent) { }
            update(key, v);
        }
    }

    private void update(String key, int v) throws Exception {
        Method reply = target.getClass().getMethod("update".concat(key), new Class[]{Integer.TYPE,Integer.TYPE});
        reply.invoke(target, new Object[]{new Integer(v),new Integer(1)});
        values.setProperty(key,Integer.toString(v));
        System.out.println("LAB-UNIT ".concat(key).concat("=").concat(Integer.toString(v)));
    }

    private void save() throws Exception {
        File pending = new File(file.getPath().concat(".tmp"));
        FileOutputStream out = new FileOutputStream(pending);
        try { values.store(out, "Delphi vehicle units"); } finally { out.close(); }
        if (!pending.renameTo(file)) throw new java.io.IOException("Unit profile rename failed");
        System.out.println("LAB-UNIT-SAVED ".concat(file.getPath()));
    }

    public synchronized Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
        for (int i=0;i<UNITS.length;i++) {
            if (!method.getName().equals("set".concat(UNITS[i]))) continue;
            int v = ((Integer)args[0]).intValue();
            if (!valid(i,v)) throw new IllegalArgumentException(UNITS[i]);
            try { update(UNITS[i],v); save(); }
            catch (Exception failure) { System.out.println("LAB-UNIT-ERROR"); failure.printStackTrace(); }
            return null;
        }
        try { return method.invoke(original,args); }
        catch (InvocationTargetException e) { throw e.getTargetException(); }
    }

    public void run() {
        try {
            File root = new File("/mnt/persist/apps").isDirectory() ? new File("/mnt/persist") : new File("/tmp");
            country = diagnostic("coding",3);
            file = new File(root, country == 6 || country == 8 || country == 2 ?
                "units-".concat(Integer.toString(country)).concat(".properties") : "delphi-units.properties");
            if (file.isFile()) {
                FileInputStream in = new FileInputStream(file);
                try { values.load(in); } finally { in.close(); }
            }
            findUnits();
            unitsReady();
            System.out.println("LAB-UNITS-READY ".concat(file.getPath()));
            equipment();
            // Wait for late persistence and startup publishers before the final update.
            for (int n=0;n<180;n++) {
                Thread.sleep(500);
                if (new File("/tmp/miblab.coords").exists()) break;
            }
            equipment();
            if (!new File("/labgl/MmxStartup.class").exists() && new File("/labmedia/menu").exists()) {
                Class bridge = Class.forName("VwComfort");
                Object car = bridge.newInstance();
                Method start = bridge.getMethod("setupVehicle",new Class[]{Object.class});
                for (int n=0;n<1200;n++) {
                    if (((Boolean)start.invoke(car,new Object[]{events})).booleanValue()) return;
                    Thread.sleep(500);
                }
                System.out.println("VW-COMFORT-UNAVAILABLE");
            }
        } catch (Throwable e) {
            System.out.println("LAB-UNITS-ERROR");
            e.printStackTrace();
            if (e instanceof InvocationTargetException)
                ((InvocationTargetException)e).getTargetException().printStackTrace();
        }
    }
}
