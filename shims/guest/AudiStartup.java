import java.io.*;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;

/** K3345 ATIP bridge. The original LSD bundle registry owns the HMI. */
public final class AudiStartup extends Thread implements java.lang.reflect.InvocationHandler {
    private static final Class I = Integer.TYPE;
    private static Object field(Object obj, String name) throws Exception {
        Class c = obj.getClass();
        Field f;
        while (true) try {
                f = c.getDeclaredField(name);
                break;
            } catch (NoSuchFieldException e) {
                c = c.getSuperclass();
                if (c == null)
                    throw e;
            }
        f.setAccessible(true);
        return f.get(obj);
    }
    private static Object call(Object obj, String name, Class[] types, Object[] args) throws Exception {
        Class c = obj instanceof Class ? (Class) obj : obj.getClass();
        Method m;
        while (true) try {
                m = c.getDeclaredMethod(name, types);
                break;
            } catch (NoSuchMethodException e) {
                c = c.getSuperclass();
                if (c == null)
                    throw e;
            }
        m.setAccessible(true);
        return m.invoke(obj instanceof Class ? null : obj, args);
    }
    private static Object get(Object obj, String name) throws Exception {
        return call(obj, name, new Class[0], new Object[0]);
    }
    private static Integer constant(String name) throws Exception {
        return (Integer) Class.forName("org.dsi.ifc.powermanagement.DSIPowerManagement")
            .getField(name)
            .get(null);
    }
    private static void panel(Object listener, String method, int id, int code, int state, int value)
        throws Exception {
        call(listener, method, new Class[] {I, I, I, I, I},
            new Object[] {new Integer(id), new Integer(code), new Integer(state), new Integer(value),
                new Integer(1)});
    }
    private static void button(Object listener, int code) throws Exception {
        if (code != 78)
            interactive = true;
        System.out.println("AUDI-KEY ".concat(Integer.toString(code)));
        panel(listener, "updateKey2", 1, code, 1, 0);
        Thread.sleep(90);
        panel(listener, "updateKey2", 1, code, 0, 90);
    }
    private static void gesture(Object listener) throws Exception {
        DataInputStream in = new DataInputStream(new FileInputStream("/tmp/miblab.coords"));
        int x, y, u, v;
        try {
            x = in.readUnsignedShort();
            y = in.readUnsignedShort();
            u = in.readUnsignedShort();
            v = in.readUnsignedShort();
        } finally {
            in.close();
        }
        System.out.println(
            "AUDI-TOUCH ".concat(Integer.toString(x)).concat(",").concat(Integer.toString(y)));
        interactive = true;
        if (u >= 32768) {
            int delta = u - 32768 - 32;
            if (Math.abs(delta) > 6)
                return;
            while (delta != 0) {
                int step = delta > 0 ? 1 : -1;
                panel(listener, "updateEncoder2", 1, 16, step, 100);
                delta -= step;
                Thread.sleep(delta == 0 ? 450 : 180);
            }
            button(listener, v);
        } else if (u != x || v != y) {
            int d = Math.abs(u - x) > Math.abs(v - y) ? x - u : y - v;
            panel(listener, "updateEncoder2", 1, 16, d > 0 ? 1 : -1, 100);
        }
    }
    // K3345 CodingReader.readCarCodingData accepts exactly 25 bytes. Read
    // before starting LSD so disk I/O cannot race the first widget lookups.
    private static final int CODING_SIZE = 25;
    private static byte[] codingInput, adaptationInput, menuInput;
    private static byte[] readRecord(String name, int size) throws IOException {
        File file = new File("/labmedia/".concat(name));
        if (!file.exists())
            return null;
        DataInputStream in = new DataInputStream(new FileInputStream(file));
        try {
            byte[] record = new byte[size];
            in.readFully(record);
            if (in.read() != -1)
                throw new IOException("Oversized Audi record ".concat(name));
            return record;
        } finally {
            in.close();
        }
    }
    private static void readback(String label, byte[] record) {
        StringBuffer line = new StringBuffer(label);
        for (int i = 0; i < record.length; i++) {
            line.append(Character.forDigit((record[i] >> 4) & 15, 16));
            line.append(Character.forDigit(record[i] & 15, 16));
        }
        System.out.println(line.toString());
    }
    private static void replaceRecord(byte[] input, byte[] record) throws IOException {
        if (record.length != input.length)
            throw new IOException("Unexpected Audi record length");
        System.arraycopy(input, 0, record, 0, input.length);
    }
    private static void applyAdaptation(Object access, long ready) throws Exception {
        // Wait for the existing CodingReader constructor to finish. Calling
        // its lazy factory during startup could allocate a second instance.
        while (System.currentTimeMillis() < ready) {
            Object provider = field(access, "sysConstProvider");
            Object reader = provider == null ? null : field(provider, "codingReader");
            if (reader == null) {
                Thread.sleep(5);
                continue;
            }
            // AbstractAdaptationImpl.adaptationData belongs to the instance,
            // unlike the static long coding and CarFuncAdapImpl records.
            Object anp = get(reader, "getAdaptationANP");
            byte[] record = (byte[]) field(anp, "adaptationData");
            if (adaptationInput != null)
                replaceRecord(adaptationInput, record);
            readback("AUDI-ADAPTATION ", record);
            if (menuInput != null)
                replaceRecord(menuInput, data("CarFuncAdapImpl", "carFunctionAdap"));
            return;
        }
        throw new IOException("Timed out waiting for Audi adaptation data");
    }
    private static void applyCoding(long ready) throws Exception {
        Field coding = Class.forName("de.audi.atip.config.carcoding.CodingImpl")
            .getDeclaredField("codingData");
        coding.setAccessible(true);
        while (System.currentTimeMillis() < ready) {
            byte[] record = (byte[]) coding.get(null);
            if (record == null) {
                Thread.sleep(5);
                continue;
            }
            if (record.length != CODING_SIZE)
                throw new IOException("Unexpected CodingImpl.codingData length");
            if (codingInput != null) {
                // Preserve references already held by the ATIP coding service.
                System.arraycopy(codingInput, 0, record, 0, CODING_SIZE);
            } else if (record[1] == 0 && record[2] == 0) {
                // Without an RCC, the OEM fallback has no car model.
                // CarCodingHelper uses 4/9/1/0 for a B9 sedan.
                record[1] = (byte) 0x94;
                record[2] = 1;
                System.out.println("AUDI-CAR-B9");
            }
            readback("AUDI-CODING ", record);
            return;
        }
        throw new IOException("Timed out waiting for CodingImpl.codingData");
    }
    private static void input(Object registry, Object access) throws Exception {
        long ready = System.currentTimeMillis() + 15000;
        try {
            applyCoding(ready);
            applyAdaptation(access, ready);
        } catch (Exception e) {
            if (codingInput != null || adaptationInput != null || menuInput != null)
                throw e;
            failure(e);
        }
        long remaining = ready - System.currentTimeMillis();
        if (remaining > 0) Thread.sleep(remaining);
        InputStream props = new FileInputStream("/labgl/audi.properties");
        try {
            saved.load(props);
        } finally {
            props.close();
        }
        startServices(registry);
        Object bundle =
            call(registry, "getBundle", new Class[] {String.class}, new Object[] {"ATIPKbdServices"});
        Object listener = field(field(bundle, "bundleActivator"), "kbdListener");
        if (listener == null)
            throw new IllegalStateException("No Audi key listener");
        File key = new File("/tmp/miblab.key");
        File touch = new File("/tmp/miblab.touch");
        button(listener, 78);
        if (!new File("/labgl/manual.sh").exists()) {
            Thread.sleep(6000);
            button(listener, 15);
            Thread.sleep(6000);
            button(listener, 78);
            return;
        }
        int poll = 0;
        while (true) {
            Thread.sleep(60);
            pulse();
            if (++poll % 5 == 0)
                try {
                    capturePresets();
                } catch (Throwable t) {
                    failure(t);
                    presetMemory = null;
                }
            if (key.exists()) {
                int code = 0;
                FileInputStream in = new FileInputStream(key);
                try {
                    int c;
                    while ((c = in.read()) >= '0' && c <= '9' && code < 100) code = code * 10 + c - '0';
                } finally {
                    in.close();
                }
                if (code == 901 || code == 902) {
                    // ComboKeyDetector dispatches key 24 for Engineering and
                    // starts AppDevelopment before key 25 for the GEM.
                    try {
                        if (code == 902) {
                            Class.forName("GemStore").getMethod("attach", new Class[0]).invoke(null, new Object[0]);
                            // K3345 SystemSMM checks model 112 for the active
                            // developer adaptation. No RCC adaptation store exists.
                            Object hmi = get(field(listener, "fwServices"), "getHmiServiceApp");
                            Object gem = call(hmi, "getChoiceModel", new Class[]{I}, new Object[]{num(112)});
                            call(gem, "setValue", new Class[]{I}, new Object[]{num(0)});
                        }
                        if (code == 901) try {
                            String[] names={"HMISWDL","SMSWDL","AppSWDL"};
                            for(int i=0;i<names.length;i++){
                                Object part=bundle(registry,names[i]);
                                if(field(part,"bundleActivator")==null)get(part,"start");
                                System.out.println("PREVIEW-START ".concat(names[i]));
                            }
                            Object mgr=field(app(registry,"AppSWDL"),"swdlDSIManager");
                            Class.forName("SwdlPreview").getMethod("attach",new Class[]{Class.forName("java.lang.Object")}).invoke(null,new Object[]{mgr});
                            call(field(services,"startupManager"),"updateComponentState",new Class[]{String.class},new Object[]{"AppSWDL"});
                            // EngineeringScreenFactory.evalCond1300009 rejects the
                            // uninitialized (-1) SWDL_IN_PROGRESS_CHOICE. Our
                            // inspection-only service is idle. Leave active states alone.
                            Object hmi=get(field(listener,"fwServices"),"getHmiServiceApp");
                            Object progress=call(hmi,"getChoiceModel",new Class[]{I},new Object[]{num(392)});
                            if (((Integer)get(progress,"getValue")).intValue()==-1)
                                call(progress,"setValue",new Class[]{I},new Object[]{num(0)});
                        } catch(Throwable e){failure(e);}
                        String group = code == 901 ? "Engineering" : "Development";
                        String[] prefixes = code == 902 ? new String[]{"App"} : new String[]{"HMI", "SM", "App"};
                        for (int i = 0; i < prefixes.length; i++) {
                            String name = prefixes[i].concat(group);
                            Object part = bundle(registry, name);
                            if (field(part, "bundleActivator") == null) get(part, "start");
                            System.out.println("LAB-BUNDLE ".concat(name).concat(get(part, "getState").toString()));
                        }
                        call(field(services, "startupManager"), "updateComponentState",
                            new Class[]{String.class}, new Object[]{"App".concat(group)});
                        Thread.sleep(400);
                        call(listener, "triggerHmiKeyPressedEvent", new Class[] {I, I},
                            new Object[] {num(code == 901 ? 24 : 25), num(0)});
                        System.out.println("AUDI-ENGINEERING-".concat(Integer.toString(code)));
                    } catch (Exception e) { failure(e); }
                } else if (code == 10 || code == 14)
                    panel(listener, "updateEncoder2", 1, 16, code == 10 ? -1 : 1, 100);
                else if (code > 0 && code < 110)
                    button(listener, code == 8 ? 16 : code);
                key.delete();
            }
            if (touch.exists()) {
                try {
                    gesture(listener);
                } finally {
                    touch.delete();
                }
            }
        }
    }
    private static Object app(Object r, String name) throws Exception {
        return field(
            call(r, "getBundle", new Class[] {String.class}, new Object[] {name}), "bundleActivator");
    }
    private static Integer num(int n) {
        return new Integer(n);
    }
    private static Object bundle(Object r, String name) throws Exception {
        return call(r, "getBundle", new Class[] {String.class}, new Object[] {name});
    }
    private static void failure(Throwable t) {
        if (t instanceof InvocationTargetException)
            t = ((InvocationTargetException) t).getTargetException();
        System.out.println("AUDI-SERVICE-ERROR ".concat(t.toString()));
        t.printStackTrace();
    }
    private static byte[] data(String name, String key) throws Exception {
        Field f = Class.forName("de.audi.atip.config.carcoding.".concat(name)).getDeclaredField(key);
        f.setAccessible(true);
        return (byte[]) f.get(null);
    }
    private static final java.util.Properties saved = new java.util.Properties();
    private static int value(String key, int fallback) {
        String v = saved.getProperty(key);
        return v == null ? fallback : Integer.parseInt(v);
    }
    private static Boolean flag(String key, boolean fallback) {
        return value(key, fallback ? 1 : 0) == 0 ? Boolean.FALSE : Boolean.TRUE;
    }
    private static synchronized void save(String key, String v) {
        saved.put(key, v);
        System.out.println("AUDI-SAVE ".concat(key).concat(" ").concat(v).concat("!"));
    }
    private static void saveValue(String key, Object v) throws Exception {
        int n;
        if (v instanceof Number)
            n = ((Number) v).intValue();
        else if (v instanceof Boolean)
            n = Boolean.TRUE.equals(v) ? 1 : 0;
        else if (key.equals("ClockDate"))
            n = (2000 + ((Number) get(v, "getYear")).intValue()) * 10000
                + ((Number) get(v, "getMonth")).intValue() * 100
                + ((Number) get(v, "getDay")).intValue();
        else if (key.equals("DoorLockingComfortOpenSettings")) {
            n = 0;
            String[] getters = {"isDriverWindow", "isCodriverWindow", "isDriverRearWindow",
                "isCodriverRearWindow", "isSunRoof", "isRearBlind"};
            for (int i = 0; i < getters.length; i++)
                if (Boolean.TRUE.equals(get(v, getters[i])))
                    n |= 1 << i;
        } else
            return;
        save(key, Integer.toString(n));
    }
    private static Object presetMemory;
    private static String lastSlots;
    private static void capturePresets() throws Exception {
        if (presetMemory == null)
            return;
        Object[] rows = (Object[]) get(presetMemory, "getList");
        StringBuffer slots = new StringBuffer();
        for (int i = 0; i < rows.length; i++) {
            if (i != 0)
                slots.append(',');
            slots.append(get(rows[i], "getPresetPos")).append(':').append(get(rows[i], "getFrequency"));
        }
        String v = slots.toString();
        if (!v.equals(lastSlots)) {
            save("Presets", v);
            lastSlots = v;
        }
    }
    private static Object services;
    private static void pair(Object o, String name, int a, int b) throws Exception {
        call(o, name, new Class[] {I, I}, new Object[] {num(a), num(b)});
    }
    private static void car(Object registry) throws Exception {
        Object domains = field(services, "domainHandler");
        pair(domains, "updateDomainStatusCar", 8, 1);
        pair(domains, "updateDomainStatusAudio", 8, 1);
        pair(domains, "updateDomainStatusTuner", 8, 1);
        // Only the disposable J9 objects are changed. CarFuncAdap IDs
        // 12 and 15 are wipers and central locking. Bit 0 enables the menu.
        byte[] flags = data("CarFuncAdapImpl", "carFunctionAdap");

        if (menuInput == null) {
            int[] ids = {12, 15, 20};
            for (int i = 0; i < ids.length; i++) flags[ids[i]] = 1;
        }
        readback("AUDI-MENU ", flags);
        String[] parts = {"HMICar", "SMCar"};
        for (int i = 0; i < parts.length; i++) {
            Object part = bundle(registry, parts[i]);
            System.out.println("AUDI-START ".concat(parts[i]).concat(get(part, "getState").toString()));
            if (field(part, "bundleActivator") == null)
                get(part, "start");
        }
        Object b = bundle(registry, "AppCar");
        System.out.println("AUDI-CAR ".concat(get(b, "getState").toString()));
        if (field(b, "bundleActivator") == null)
            get(b, "start");
        Object car = field(field(b, "bundleActivator"), "carApplication");
        java.util.List list = (java.util.List) field(car, "components");
        for (int i = 0; i < list.size(); i++) try {
                Object component = list.get(i);
                String n = component.getClass().getName();
                System.out.println("AUDI-COMP ".concat(n));
                if (n.endsWith("WiperComponentEvo") || n.endsWith("EasyEntryComponentEvo"))
                    comfort(component, "Wiper");
                if (n.endsWith("DoorLockingComponentEvo"))
                    comfort(component, "DoorLocking");
            } catch (Throwable t) {
                failure(t);
            }
        Object mer = get(car, "getMenuEntryRegistry");
        Class z = Boolean.TYPE;
        call(mer, "updateClampState", new Class[] {z, z, z, z},
            new Object[] {Boolean.TRUE, Boolean.TRUE, Boolean.TRUE, Boolean.FALSE});
        call(mer, "updateStandStill", new Class[] {z}, new Object[] {Boolean.TRUE});
        Object sm = field(services, "startupManager");
        call(sm, "updateComponentState", new Class[] {String.class}, new Object[] {"AppCar"});
        System.out.println("AUDI-VEHICLE-READY");
    }
    private static final String CLOCK = "org.dsi.ifc.cartimeunitslanguage.";
    private static Class clockType(String name) throws Exception {
        return Class.forName(CLOCK.concat(name));
    }
    private static Object construct(String name, Class[] types, Object[] args) throws Exception {
        return clockType(name).getConstructor(types).newInstance(args);
    }
    private static void update(Object target, String name, Class type, Object value) throws Exception {
        call(target, "update".concat(name), new Class[] {type, I}, new Object[] {value, num(1)});
    }
    private static volatile boolean interactive;
    private static Object clockManager;
    private static volatile long timeBase;
    private static long lastTick;
    private static void pulse() throws Exception {
        if (clockManager == null)
            return;
        long now = System.currentTimeMillis() / 1000;
        if (now == lastTick)
            return;
        lastTick = now;
        int sec = (int) ((now - timeBase + 86400) % 86400);
        setTime(clockManager,
            new Object[] {new Byte((byte) (sec / 3600)), new Byte((byte) (sec / 60 % 60)),
                new Byte((byte) (sec % 60))});
    }
    private static Object clockHandler;
    private static void clockState() throws Exception {
        if (clockHandler == null)
            return;
        Object model = field(clockHandler, "timeVisibilityModel");
        System.out.println("AUDI-TIME-VIS ".concat(get(model, "getValue").toString())
                .concat(" clamp=")
                .concat(field(clockHandler, "clamp15").toString()));
    }
    private static void clock(Object registry) throws Exception {
        String[] names = {"HMISettings", "SMSettings", "AppSettings"};
        for (int i = 0; i < names.length; i++) {
            Object part = bundle(registry, names[i]);
            if (field(part, "bundleActivator") == null)
                get(part, "start");
        }
        Object env = get(app(registry, "AppSettings"), "getEnv");
        Object manager = get(env, "getDSIManager");
        AudiStartup bridge = new AudiStartup();
        bridge.component = manager;
        Class service = clockType("DSICarTimeUnitsLanguage");
        call(manager, "setDSI", new Class[] {service}, new Object[] {proxy(service, bridge)});
        Class opt = Class.forName("org.dsi.ifc.global.CarViewOption");
        Object on = opt.getConstructor(new Class[] {I, I}).newInstance(new Object[] {num(2), num(0)});
        Object off = opt.newInstance();
        Class z = Boolean.TYPE;
        Object sources = construct("ClockSources", new Class[] {z, z, z},
            new Object[] {Boolean.TRUE, Boolean.FALSE, Boolean.FALSE});
        int mode = adaptationInput == null ? 0 : adaptationInput[14] & 255;
        if (mode > 3) mode = 0;
        int region = codingInput == null ? 0 : codingInput[3] & 255;
        boolean european = region == 1 || region == 8;
        boolean japanese = region == 6;
        Object config = construct(
            "ClockConfig", new Class[] {I, sources.getClass()}, new Object[] {num(mode), sources});
        Object options = construct("ClockViewOptions",
            new Class[] {opt, opt, opt, opt, opt, opt, opt, config.getClass()},
            new Object[] {on, on, off, adaptationInput != null && mode == 0 ? off : on, off, off, off, config});
        update(manager, "ClockViewOptions", options.getClass(), options);
        Object handler = get(env, "getTimeHandler");
        Class unit = clockType("UnitmasterViewOptions");
        Object units = unit.newInstance();
        unit.getField("clockFormat").set(units, on);
        unit.getField("dateFormat").set(units, on);
        call(handler, "setUnitmasterViewOptions", new Class[] {unit}, new Object[] {units});
        call(handler, "updateClampState", new Class[] {z, z, z, z},
            new Object[] {Boolean.TRUE, Boolean.TRUE, Boolean.TRUE, Boolean.FALSE});
        pair(manager, "updateClockFormat", value("ClockFormat", european || japanese ? 0 : 1), 1);
        pair(manager, "updateDateFormat", value("DateFormat", japanese ? 2 : european ? 0 : 1), 1);
        update(manager, "ClockDayLightSaving", z, adaptationInput != null && mode == 0 ?
            Boolean.FALSE : flag("ClockDayLightSaving", false));
        System.out.println("AUDI-CLOCK-REGION ".concat(Integer.toString(region)).concat(" DST ").concat(Integer.toString(mode)));
        int day = value("ClockDate", 20000101), sec = value("ClockTime", 0);
        Object date = construct("ClockDate", new Class[] {Short.TYPE, Byte.TYPE, Byte.TYPE},
            new Object[] {new Short((short) (day / 10000 - 2000)), new Byte((byte) (day / 100 % 100)),
                new Byte((byte) (day % 100))});
        update(manager, "ClockDate", date.getClass(), date);
        setTime(manager,
            new Object[] {new Byte((byte) (sec / 3600)), new Byte((byte) (sec / 60 % 60)),
                new Byte((byte) (sec % 60))});
        timeBase = System.currentTimeMillis() / 1000 - sec;
        clockManager = manager;
        // The OEM handler discards the first three samples after reset.
        for (int i = 0; i < 3; i++) {
            lastTick = 0;
            pulse();
        }
        clockHandler = handler;
        get(handler, "activateTimeMenuEntry");
        call(field(services, "startupManager"), "updateComponentState", new Class[] {String.class},
            new Object[] {"AppSettings"});
        clockState();
        System.out.println("AUDI-CLOCK-READY");
    }
    private static void setTime(Object manager, Object[] args) throws Exception {
        Object time = construct("ClockTime",
            new Class[] {Byte.TYPE, Byte.TYPE, Byte.TYPE, Float.TYPE, Boolean.TYPE},
            new Object[] {args[0], args[1], args[2], new Float(0), Boolean.FALSE});
        update(manager, "ClockTime", time.getClass(), time);
    }
    private Object component;
    private static Object proxy(Class c, AudiStartup handler) {
        return java.lang.reflect.Proxy.newProxyInstance(c.getClassLoader(), new Class[] {c}, handler);
    }
    private static void comfort(Object target, String kind) throws Exception {
        AudiStartup handler = new AudiStartup();
        handler.component = target;
        Object service = proxy(Class.forName("org.dsi.ifc.carcomfort.DSICarComfort"), handler);
        call(target, "setSimulatedDSI", new Class[] {Class.forName("org.dsi.ifc.base.DSIBase")},
            new Object[] {service});
        Class option = Class.forName("org.dsi.ifc.global.CarViewOption");
        Object enabled =
            option.getConstructor(new Class[] {I, I}).newInstance(new Object[] {num(2), num(0)});
        Class view = Class.forName("org.dsi.ifc.carcomfort.".concat(kind).concat("ViewOptions"));
        Object v = view.newInstance();
        Field[] fs = view.getFields();
        for (int i = 0; i < fs.length; i++)
            if (fs[i].getType() == option)
                fs[i].set(v, enabled);
        if (kind.equals("DoorLocking")) {
            Object cfg = Class.forName("org.dsi.ifc.carcomfort.DoorLockingConfiguration").newInstance();
            cfg.getClass().getField("numberOfDoors").setInt(cfg, 4);
            cfg.getClass().getField("numberOfWindows").setInt(cfg, 4);
            view.getField("configuration").set(v, cfg);
        }
        call(target, "update".concat(kind).concat("ViewOptions"), new Class[] {view, I},
            new Object[] {v, num(1)});
        if (kind.equals("DoorLocking")) {
            Class settings = Class.forName("org.dsi.ifc.carcomfort.DoorLockingComfortOpenSettings");
            Object[] bits = new Object[6];
            Class[] types = new Class[6];
            for (int i = 0; i < 6; i++) {
                types[i] = Boolean.TYPE;
                bits[i] = (value("DoorLockingComfortOpenSettings", 0) & (1 << i)) != 0 ? Boolean.TRUE
                                                                                       : Boolean.FALSE;
            }
            call(target, "updateDoorLockingComfortOpenSettings", new Class[] {settings, I},
                new Object[] {settings.getConstructor(types).newInstance(bits), num(1)});
            pair(target, "updateDoorLockingAutoLock", value("DoorLockingAutoLock", 0), 1);
            String[] more = {"DoorLockingUnlockingMode", "DoorLockingClBootLock",
                "DoorLockingMirrorProtection", "DoorLockingConfirmation", "DoorLockingAutoUnlock"};
            for (int j = 0; j < more.length; j++)
                if (saved.containsKey(more[j])) {
                    if (j == 0)
                        pair(target, "update".concat(more[j]), value(more[j], 0), 1);
                    else
                        update(target, more[j], Boolean.TYPE, flag(more[j], false));
                }
        } else if (target.getClass().getName().endsWith("EasyEntryComponentEvo")) {
            call(target, "updateEasyEntrySteeringColumn", new Class[] {Boolean.TYPE, I},
                new Object[] {flag("EasyEntrySteeringColumn", false), num(1)});
        } else
            call(target, "updateWiperRainSensorOnOff", new Class[] {Boolean.TYPE, I},
                new Object[] {flag("WiperRainSensorOnOff", true), num(1)});
        System.out.println("AUDI-COMFORT ".concat(kind));
    }
    // Seed the OEM radio memory list and report synthetic FM hardware.
    // Frequencies, limits and channel spacing are in kHz.
    private static void presets(Object registry) throws Exception {
        Object app = field(app(registry, "AppTuner"), "appTuner");
        Object memory = field(app, "memory");
        Class station = Class.forName("de.audi.tuner.app.amfm.AMFMStation");
        Class container = Class.forName("de.audi.tuner.app.TunerObjectContainer");
        Class basic = Class.forName("org.dsi.ifc.radio.Station");
        Object[] stations = (Object[]) java.lang.reflect.Array.newInstance(basic, freqs.length);
        for (int i = 0; i < freqs.length; i++) {
            Object st =
                station
                    .getConstructor(
                        new Class[] {String.class, Long.TYPE, I, I, I, Boolean.TYPE, Boolean.TYPE})
                    .newInstance(new Object[] {"LAB ".concat(Integer.toString(i + 1)),
                        new Long(freqs[i]), num(100 + i), num(0), num(1), Boolean.FALSE, Boolean.FALSE});
            stations[i] = st;
        }
        java.util.StringTokenizer slots =
            new java.util.StringTokenizer(saved.getProperty("Presets", "1:88300,2:95100,3:102500"), ",");
        while (slots.hasMoreTokens()) {
            String item = slots.nextToken();
            int idx = item.indexOf(':');
            int slot = Integer.parseInt(item.substring(0, idx)) - 1;
            int freq = Integer.parseInt(item.substring(idx + 1));
            Object st = stations[indexOf(freq)];
            Object row =
                container.getConstructor(new Class[] {Object.class}).newInstance(new Object[] {st});
            call(memory, "storeStationAt", new Class[] {container, I}, new Object[] {row, num(slot)});
            System.out.println("AUDI-PRESET ".concat(st.toString()));
        }
        Class radio = Class.forName("org.dsi.ifc.radio.DSIAMFMTuner");
        AudiStartup adapter = new AudiStartup();
        adapter.stations = stations;
        adapter.listener = field(app, "dsiAMFMTunerListener");
        adapter.fm = get(
            get(Class.forName("de.audi.tuner.app.TunerProxyManager"), "getInstance"), "getAmFmTuner");
        adapter.up = field(adapter.fm, "dsiUpManager");
        Object tuner = proxy(radio, adapter);
        Object audio = get(app, "getTunerAudioMgmt");
        adapter.audio = audio;
        Class ac = Class.forName("de.audi.atip.audio.HMIAudioService");
        call(audio, "setDeviceService", new Class[] {ac}, new Object[] {proxy(ac, adapter)});
        call(audio, "updateAMAvailable", new Class[] {Boolean.TYPE}, new Object[] {Boolean.TRUE});
        pair(audio, "startConnection", 12, 0);
        pair(audio, "fadedIn", 12, 0);
        call(app, "addService", new Class[] {Object.class, Object.class, Object.class},
            new Object[] {tuner, radio.getName(), null});
        Object listener = field(app, "dsiAMFMTunerListener");
        Thread.sleep(400);
        pair(listener, "updateDetectedDevice", 4, 1);
        call(listener, "updateAvailability", new Class[] {I, I}, new Object[] {num(2), num(1)});
        Class band = Class.forName("org.dsi.ifc.radio.WavebandInfo");
        Class l = Long.TYPE;
        Object[] bands = (Object[]) java.lang.reflect.Array.newInstance(band, 1);
        bands[0] = band.getConstructor(new Class[] {I, l, l, l, l})
                       .newInstance(new Object[] {
                           num(1), new Long(87900), new Long(107900), new Long(200), new Long(1000)});
        call(adapter.fm, "updateWavebandInfoList", new Class[] {bands.getClass()}, new Object[] {bands});
        call(
            adapter.up, "updateStationList", new Class[] {stations.getClass()}, new Object[] {stations});
        call(adapter.fm, "updateSelectedStation", new Class[] {station},
            new Object[] {stations[indexOf(value("Station", 88300))]});
        presetMemory = memory;
        adapter.start();
        System.out.println("AUDI-TUNER");
    }
    private static final int[] freqs = {88300, 95100, 102500};
    private static int indexOf(int freq) {
        for (int i = 0; i < freqs.length; i++)
            if (freqs[i] == freq)
                return i;
        return 0;
    }
    private Object audio, listener, up, fm;
    private Object[] stations;
    private java.util.Vector jobs = new java.util.Vector();
    private void respond(String name, Object[] args) throws Exception {
        int value = ((Number) args[0]).intValue();

        if (name.equals("requestConnection"))
            pair(audio, "startConnection", value, 0);
        else if (name.equals("fadeToConnection"))
            pair(audio, "fadedIn", value, 0);
        else if (name.equals("switchLinkingDeviceUsage"))
            pair(listener, "updateLinkingUsageStatus", value, 1);
        else {
            // AMFM issues a cold-start tune after receiving the initial station list.
            if (!interactive && value == 88300)
                value = value("Station", 88300);
            boolean tuned = false;
            for (int i = 0; i < freqs.length; i++)
                if (freqs[i] == value) {
                    tuned = true;
                    call(listener, "updateSelectedStation",
                        new Class[] {stations.getClass().getComponentType(), I},
                        new Object[] {stations[i], num(1)});
                    call(fm, "updateSelectedStation", new Class[] {stations[i].getClass()},
                        new Object[] {stations[i]});
                }
            call(listener, name.concat("Status"), new Class[] {I}, new Object[] {num(tuned ? 2 : 4)});
            if (!tuned)
                return;
            save("Station", Integer.toString(value));
            System.out.println("AUDI-TUNED ".concat(Integer.toString(value)).concat(" kHz"));
        }
    }
    private Object soundListener;
    private String[] channels = {"Balance", "Fader", "Bass", "Treble", "NoiseCompensation"};
    private int[] levels = new int[5];
    private void level(int i, int terminal) throws Exception {
        call(soundListener, "update".concat(channels[i]), new Class[] {I, I, Short.TYPE, I},
            new Object[] {num(12), num(terminal), new Short((short) levels[i]), num(1)});
        System.out.println(
            "AUDI-SOUND ".concat(channels[i]).concat(" ").concat(Integer.toString(levels[i])));
    }
    private Object stockStorage, storageListener;
    private static byte[] visibleLanguages, defaultLanguages;
    private static void supplyLanguages(Object access) throws Exception {
        Object store = get(access,"getStorageMgr");
        if (store == null) return;
        store = field(store,"storageProvider");
        Field member = store.getClass().getDeclaredField("provider");
        member.setAccessible(true);
        Object target = member.get(store);
        if (target == null) return;
        AudiStartup bench = new AudiStartup();
        bench.stockStorage = target;
        bench.storageListener = store;
        member.set(store,proxy(member.getType(),bench));
        System.out.println("AUDI-ODIS-READY");
    }
    public Object invoke(Object proxy, Method m, Object[] args) throws Throwable {
        if (stockStorage != null) {
            if (("readBufferTimeout".equals(m.getName()) || "readBuffer".equals(m.getName())) &&
                ((Integer)args[0]).intValue()==52166966) {
                int key = ((Long)args[1]).intValue();
                byte[] record = key==201 ? visibleLanguages : key==202 ? defaultLanguages : null;
                if (record != null) {
                    readback(key==201 ? "AUDI-LANGUAGES " : "AUDI-FURTHER ",record);
                    Object success = m.getDeclaringClass().getField("ERRORCODE_NO_ERRORS").get(null);
                    call(storageListener,"readBuffer",new Class[]{I,Long.TYPE,byte[].class,I},
                        new Object[]{args[0],args[1],record.clone(),success});
                    return null;
                }
            }
            try { m.setAccessible(true); return m.invoke(stockStorage,args); }
            catch (InvocationTargetException failure) { throw failure.getTargetException(); }
        }
        String n = m.getName();
        if (component != null || soundListener != null && !n.startsWith("get"))
            System.out.println("AUDI-REQUEST ".concat(n));
        if (audio != null
            && (n.equals("requestConnection") || n.equals("fadeToConnection")
                || n.equals("switchLinkingDeviceUsage") || n.equals("selectFrequency")
                || n.equals("selectStation")))
            jobs.addElement(new Object[] {n, args});
        if (component != null && n.equals("setClockTime")) {
            setTime(component, args);
            int seconds = 0;
            for (int j = 0; j < 3; j++) seconds = seconds * 60 + ((Number) args[j]).intValue();
            timeBase = System.currentTimeMillis() / 1000 - seconds;
            save("ClockTime", Integer.toString(seconds));
        }
        if (component != null && !n.equals("setNotification") && n.startsWith("set") && args != null
            && args.length == 1) {
            call(component, "update".concat(n.substring(3)), new Class[] {m.getParameterTypes()[0], I},
                new Object[] {args[0], num(1)});
            saveValue(n.substring(3), args[0]);
        }
        if (n.equals("getActiveEntertainmentConnection") || n.equals("getActiveConnection"))
            return num(12);
        if (n.equals("isActive"))
            return num(12).equals(args[0]) ? Boolean.TRUE : Boolean.FALSE;
        if (n.equals("toString"))
            return "AudiBench";
        if (n.equals("hashCode"))
            return num(System.identityHashCode(proxy));
        if (n.equals("equals"))
            return proxy == args[0] ? Boolean.TRUE : Boolean.FALSE;
        for (int i = 0; i < channels.length; i++)
            if (n.endsWith(channels[i]) && args != null && args.length == 3) {
                int value = ((Number) args[2]).intValue();
                if (n.startsWith("increase"))
                    value = levels[i] + value;
                if (n.startsWith("decrease"))
                    value = levels[i] - value;
                levels[i] = Math.max(i == 4 ? 0 : -9, Math.min(i == 4 ? 7 : 9, value));
                level(i, ((Number) args[1]).intValue());
                save(channels[i], Integer.toString(levels[i]));
            }
        if (m.getReturnType() == I)
            return num(0);
        if (m.getReturnType() == Boolean.TYPE)
            return Boolean.FALSE;
        return null;
    }
    private void sound(Object registry) throws Exception {
        // Startup can still be creating AppTone when the manual bridge opens.
        Object tone = null;
        for (int attempt = 0; attempt < 50 && tone == null; attempt++) {
            Object activator = app(registry, "AppTone");
            if (activator != null) tone = field(activator, "app");
            if (tone == null) Thread.sleep(100);
        }
        if (tone == null) throw new IllegalStateException("AppTone not ready");
        soundListener = field(tone, "dsiSoundListener");
        String[] types = {"org.dsi.ifc.audio.DSISound", "de.audi.atip.audio.HMIAudioService"};
        for (int i = 0; i < types.length; i++) {
            Class c = Class.forName(types[i]);
            Object service =
                java.lang.reflect.Proxy.newProxyInstance(c.getClassLoader(), new Class[] {c}, this);
            call(tone, "setService", new Class[] {Object.class}, new Object[] {service});
        }
        Class ac = Class.forName("org.dsi.ifc.audio.AmplifierCapabilities");
        Class z = Boolean.TYPE;
        Object amp =
            ac.getConstructor(new Class[] {I, z, z, z, I})
                .newInstance(new Object[] {num(2), Boolean.TRUE, Boolean.TRUE, Boolean.FALSE, num(0)});
        call(soundListener, "updateActiveAmplifierCapabilities", new Class[] {ac, I},
            new Object[] {amp, num(1)});
        Object audio = field(tone, "atipAudioListener");
        call(audio, "updateActiveConnection", new Class[] {I, I}, new Object[] {num(12), num(0)});
        call(audio, "updateActiveEntertainmentConnection", new Class[] {I, I},
            new Object[] {num(12), num(0)});
        call(field(tone, "audioListener"), "updateAMAvailable", new Class[] {z},
            new Object[] {Boolean.TRUE});
        for (int i = 0; i < channels.length; i++) {
            call(soundListener, "update".concat(channels[i]).concat("Range"), new Class[] {I, I, I},
                new Object[] {num(i == 4 ? 0 : -9), num(i == 4 ? 7 : 9), num(1)});
            levels[i] = value(channels[i], 0);
            level(i, 0);
        }
        pair(field(tone, "audioListener"), "startConnection", 12, 0);
        pair(field(tone, "audioListener"), "fadedIn", 12, 0);
        call(tone, "setToneReady", new Class[] {Boolean.TYPE}, new Object[] {Boolean.TRUE});
        Object env = field(tone, "env");
        java.lang.reflect.Constructor ctor = Class.forName("de.audi.tone.app.GreyOutAndExitHandler")
                                                 .getDeclaredConstructor(new Class[] {env.getClass()});
        ctor.setAccessible(true);
        Object handler = ctor.newInstance(new Object[] {env});
        pair(handler, "updateActiveConnection", 12, 0);
        pair(handler, "updateActiveEntertainmentConnection", 12, 0);
        System.out.println("AUDI-TONE-READY");
    }
    private static void activateAudio(Object registry) throws Exception {
        Object manager = field(app(registry, "ATIPAudio"), "audioManager");
        Object handler = get(manager, "getAudioHandler");
        // DSIAudioListenerImpl maps AMAvailable=3 to system model 30.
        call(handler, "updateAMAvailable", new Class[] {I, I, I}, new Object[] {num(3), num(1), num(1)});
        System.out.println("AUDI-AUDIO-AVAILABLE");
    }
    private static void startServices(Object registry) {
        try {
            activateAudio(registry);
        } catch (Throwable t) {
            failure(t);
        }
        try {
            car(registry);
        } catch (Throwable t) {
            failure(t);
        }
        try {
            clock(registry);
        } catch (Throwable t) {
            failure(t);
        }
        try {
            new AudiStartup().sound(registry);
        } catch (Throwable t) {
            failure(t);
        }
        try {
            presets(registry);
        } catch (Throwable t) {
            failure(t);
        }
    }
    // Answer tuner requests after its command listener has returned.
    public void run() {
        try {
            if (audio != null) {
                while (true) {
                    Thread.sleep(80);
                    if (jobs.size() == 0)
                        continue;
                    Object[] job = (Object[]) jobs.elementAt(0);
                    jobs.removeElementAt(0);
                    try {
                        respond((String) job[0], (Object[]) job[1]);
                    } catch (Throwable t) {
                        failure(t);
                    }
                }
            }
            Thread.sleep(1600);
            Object registry = get(Class.forName("de.dreisoft.lsd.BundleRegistry"), "getInstance");
            for (int n = 0; n < 300; n++) {
                Thread.sleep(100);
                Object bundle =
                    call(registry, "getBundle", new Class[] {String.class}, new Object[] {"ATIPImpl"});
                if (bundle == null)
                    continue;
                Object fw = field(bundle, "bundleActivator");
                if (fw == null)
                    continue;
                Object access = field(fw, "frameworkAccess");
                if (access == null)
                    continue;
                services = field(access, "fwServices");
                if (services == null)
                    continue;
                Object power = field(services, "powerManager");
                if (power == null)
                    continue;
                Object listener = get(power, "getPwrDSIHandler");
                if (listener == null || field(listener, "dsiPwr") == null)
                    continue;
                if (visibleLanguages!=null || defaultLanguages!=null) {
                    try { supplyLanguages(access); }
                    catch (Throwable problem) { System.out.println("AUDI-ODIS-ERROR"); problem.printStackTrace(); }
                }
                Thread.sleep(400);
                call(listener, "updatePowerManagementState", new Class[] {I, I, I},
                    new Object[] {
                        constant("POWERSTATE_ON"), constant("POWEREVENT_CLAMP_15_ON"), new Integer(1)});
                System.out.println("AUDI-POWER-ON");
                Class signal = Class.forName("org.dsi.ifc.powermanagement.ClampSignal");
                Class z = Boolean.TYPE;
                Object clamp = signal.getConstructor(new Class[] {z, z, z, z})
                                   .newInstance(new Object[] {
                                       Boolean.TRUE, Boolean.TRUE, Boolean.TRUE, Boolean.FALSE});
                call(listener, "updateClampSignal", new Class[] {signal, I},
                    new Object[] {clamp, new Integer(1)});
                System.out.println("AUDI-CLAMP-15");
                input(registry, access);
                return;
            }
            throw new IllegalStateException("Power listener unavailable");
        } catch (Throwable problem) {
            System.out.println("AUDI-BRIDGE-FAIL");
            problem.printStackTrace();
            if (problem instanceof InvocationTargetException)
                ((InvocationTargetException) problem).getTargetException().printStackTrace();
        }
    }
    public static void main(String[] args) throws Exception {
        visibleLanguages = readRecord("languages",389);
        defaultLanguages = readRecord("further",22);
        codingInput = readRecord("coding", CODING_SIZE);
        adaptationInput = readRecord("adaptation", 52);
        menuInput = readRecord("menu", 60);
        new AudiStartup().start();
        Class.forName("de.dreisoft.lsd.LSD")
            .getMethod("main", new Class[] {args.getClass()})
            .invoke(null, new Object[] {args});
    }
}
