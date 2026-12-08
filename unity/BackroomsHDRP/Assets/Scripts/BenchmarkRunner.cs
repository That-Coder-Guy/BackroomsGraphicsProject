using System.Collections.Generic;
using System.IO;
using Unity.Profiling;
using UnityEngine;
using UnityEngine.Profiling;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
using UnityEngine.SceneManagement;

/// <summary>
/// The camera of every map scene, in one of two modes. By default it runs the benchmark, walking the
/// map's precomputed route at a frame cap of 120 FPS, writing frame times and render stats to the
/// file named by -out and saving one screenshot next to it. With -walk it is moved by mouse and
/// keyboard instead, V switches the display and O shows an overhead view. In both modes it places
/// the ceiling lights.
/// </summary>
public class BenchmarkRunner : MonoBehaviour
{
    // The map's name, such as markov_121_101, set by MapBuilder
    public string mapTag;
    // Off in the baked scenes made by LightBaking.cs, where the light is in the lightmaps
    public bool spawnFixtureLights = true;

    // Meters per second along the route
    const float Speed = 8f;
    const float EyeHeight = 1.6f;
    // Seconds left out of the statistics at the start
    const float Warmup = 2f;
    // Luminance of a ceiling panel's lens material and area light
    const float PanelNits = 1500f;
    // HDRP's hard limit of area lights on screen
    const int MaxLightsOn = 1024;

    // startOverhead is carried over when V switches to the other lighting scene
    string outPath = "benchmark_result.json", shotPath;
    bool walk, startOverhead;

    /// <summary>
    /// Called by Unity when the map scene starts. Reads the command line, loads the camera route,
    /// places the ceiling lights, starts walk mode when asked and starts the render counters.
    /// The player keeps rendering when its window loses focus, and the benchmark's screenshot goes
    /// next to its result with the same name. The render counters only work in development builds.
    /// </summary>
    void Start()
    {
        Application.runInBackground = true;
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = 120;
        var args = System.Environment.GetCommandLineArgs();
        for (int i = 0; i < args.Length; i++)
        {
            bool hasValue = i + 1 < args.Length;
            if (args[i] == "-out" && hasValue) outPath = args[i + 1];
            if (args[i] == "-walk") walk = true;
        }
        if (!walk) shotPath = Path.ChangeExtension(outPath, ".png");

        var flat = ReadPoints(mapTag + "_path.json");
        route = new Vector3[flat.Length / 2];
        for (int i = 0; i < route.Length; i++) route[i] = MapToWorld(flat[2 * i], flat[2 * i + 1]);
        transform.position = route[0];
        shotPoint = FindShotPoint();

        if (spawnFixtureLights) SpawnFixtureLights();
        FindDisplays();
        if (walk) StartWalk();
        LimitFixtureLights();

        drawCalls = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Draw Calls Count");
        setPass = ProfilerRecorder.StartNew(ProfilerCategory.Render, "SetPass Calls Count");
        batches = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Batches Count");
        triangles = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Triangles Count");
        vertices = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Vertices Count");
    }

    /// <summary>
    /// Blender x and y meters on the floor to the Unity world position at eye height. The USD import
    /// maps Blender's x, y and z to Unity's x, z and y.
    /// </summary>
    /// <param name="x">Blender x in meters.</param>
    /// <param name="y">Blender y in meters.</param>
    /// <returns>The point in Unity's world at eye height.</returns>
    static Vector3 MapToWorld(float x, float y)
    {
        return new Vector3(x, EyeHeight, y);
    }

    /// <summary>
    /// Reads a JSON file from StreamingAssets that holds one flat list of numbers, x0, y0, x1, y1 and so on.
    /// </summary>
    /// <param name="fileName">The file's name in StreamingAssets, such as markov_121_101_lights.json.</param>
    /// <returns>The flat list of numbers, or an empty list when the file does not exist.</returns>
    static float[] ReadPoints(string fileName)
    {
        var path = Path.Combine(Application.streamingAssetsPath, fileName);
        return File.Exists(path) ? JsonUtility.FromJson<PointList>(File.ReadAllText(path)).flat : new float[0];
    }

    // A class around the list, because JsonUtility cannot read nested arrays
    [System.Serializable] class PointList { public float[] flat; }

    readonly List<Light> fixtureLights = new List<Light>();

    /// <summary>
    /// One rectangular area light under each ceiling panel, the same size and luminance as the glowing
    /// lens. HDRP computes area lights exactly, so direct light has no ray-tracing noise and the
    /// ray-traced GI only carries the bounce. They cast no shadows, because shadow maps left bands on
    /// the walls and ray-traced shadows cost too much, so their light passes through walls. The baked
    /// scenes made by LightBaking.cs fix that. Lights stay on however far they are from the camera,
    /// with LimitFixtureLights as the one exception. Public so LightBaking can place the same lights.
    /// Each light sits just below its lens and is turned to face down, because area lights shine along +Z.
    /// </summary>
    /// <returns>The FixtureLights object that holds every light.</returns>
    public Transform SpawnFixtureLights()
    {
        var flat = ReadPoints(mapTag + "_lights.json");
        var parent = new GameObject("FixtureLights").transform;
        for (int i = 0; i + 1 < flat.Length; i += 2)
        {
            var position = MapToWorld(flat[i], flat[i + 1]);
            var go = new GameObject("FixtureLight");
            go.transform.SetParent(parent, false);
            go.transform.SetPositionAndRotation(new Vector3(position.x, 2.94f, position.z),
                                                Quaternion.Euler(90f, 0f, 0f));
            var hd = go.AddHDLight(LightType.Rectangle);
            hd.SetAreaLightSize(new Vector2(1.2f, 0.6f));
            hd.SetRange(12f);
            hd.EnableShadows(false);
            var light = go.GetComponent<Light>();
            light.lightUnit = LightUnit.Nits;
            light.intensity = PanelNits;
            light.color = new Color(1f, 0.95f, 0.8f);
            fixtureLights.Add(light);
        }
        // The glowing lens stays visible to the camera, but GI rays must not see it, or its light
        // would be counted twice, once as a light and once as emission
        foreach (var r in FindObjectsByType<MeshRenderer>(FindObjectsSortMode.None))
            if (r.name.Contains("lights"))
                r.rayTracingMode = UnityEngine.Experimental.Rendering.RayTracingMode.Off;
        return parent;
    }

    /// <summary>
    /// HDRP draws at most 1024 area lights at once and skips the rest in no particular order, so it
    /// could skip a light right next to the camera. Maps with more lights than that, which are the
    /// 200 x 200 maps, keep the nearest 1024 on. The 121 x 121 maps have all their lights on.
    /// </summary>
    void LimitFixtureLights()
    {
        if (fixtureLights.Count <= MaxLightsOn) return;
        var here = transform.position;
        fixtureLights.Sort((a, b) => (a.transform.position - here).sqrMagnitude
                                     .CompareTo((b.transform.position - here).sqrMagnitude));
        for (int i = 0; i < fixtureLights.Count; i++) fixtureLights[i].enabled = i < MaxLightsOn;
    }

    Vector3[] route;
    int segment, shotPoint;
    float elapsed;
    bool shotTaken;
    // Frames left out of the statistics, because the screenshot stalls a few
    int skipFrames;
    readonly List<float> frameMs = new List<float>();
    readonly List<float> gpuMs = new List<float>();
    readonly FrameTiming[] timing = new FrameTiming[1];
    ProfilerRecorder drawCalls, setPass, triangles, vertices, batches;

    /// <summary>
    /// Called by Unity every frame. In benchmark mode it records the frame and GPU times, takes the
    /// screenshot and moves the camera along the route, and writes the result once the route ends.
    /// In walk mode it hands over to Walk, and records nothing. The GPU time shows how much headroom
    /// the frame cap hides.
    /// </summary>
    void Update()
    {
        elapsed += Time.unscaledDeltaTime;
        if (Time.frameCount % 15 == 0) LimitFixtureLights();
        if (walk) { Walk(); return; }

        if (elapsed > Warmup && skipFrames <= 0)
        {
            frameMs.Add(Time.unscaledDeltaTime * 1000f);
            FrameTimingManager.CaptureFrameTimings();
            if (FrameTimingManager.GetLatestTimings(1, timing) == 1 && timing[0].gpuFrameTime > 0)
                gpuMs.Add((float)timing[0].gpuFrameTime);
        }
        skipFrames--;

        // One screenshot, at the route point picked by FindShotPoint
        if (shotPath != null && !shotTaken && segment >= shotPoint)
        {
            ScreenCapture.CaptureScreenshot(shotPath);
            shotTaken = true;
            skipFrames = 10;
        }

        // Walk toward the next route point, turning smoothly to face where we are going
        if (segment + 1 >= route.Length) { Finish(); return; }
        var target = route[segment + 1];
        var direction = target - transform.position;
        if (direction.sqrMagnitude > 1e-4f)
            transform.rotation = Quaternion.Slerp(transform.rotation, Quaternion.LookRotation(direction), 4f * Time.deltaTime);
        transform.position = Vector3.MoveTowards(transform.position, target, Speed * Time.deltaTime);
        if ((transform.position - target).sqrMagnitude < 1e-4f) segment++;
    }

    /// <summary>
    /// Picks the route point where the screenshot is taken, the middle of the longest straight stretch
    /// of the route. By the middle the camera has finished turning into the stretch and still has open
    /// floor ahead. A place on the route is the same in every run, unlike a time, so a map's real-time
    /// and baked screenshots show the same view. Stretches whose middle comes before the warm-up ends
    /// are left out.
    /// </summary>
    /// <returns>The index of the route point, or 0 when no stretch qualifies.</returns>
    int FindShotPoint()
    {
        int best = 0, bestLength = 0, start = 0;
        for (int i = 1; i < route.Length; i++)
        {
            bool turnsHere = i + 1 == route.Length || Vector3.Angle(route[i] - route[i - 1], route[i + 1] - route[i]) > 1f;
            if (!turnsHere) continue;
            int middle = (start + i) / 2;
            float secondsToMiddle = (route[1] - route[0]).magnitude * middle / Speed;
            if (i - start > bestLength && secondsToMiddle >= Warmup) { best = middle; bestLength = i - start; }
            start = i;
        }
        return best;
    }

    /// <summary>
    /// Works out the frame-rate statistics of the run, writes them with the render counters and
    /// ray-tracing settings to the -out file as JSON, and quits. The 1% and 0.1% lows come from the
    /// 99th and 99.9th percentile frame times. The graphics API and ray-tracing fields prove that ray
    /// tracing really ran, because HDRP falls back to screen space without saying so. Every frame's
    /// time and GPU time are also written in the order they were recorded, with their quartiles and
    /// 95th and 99th percentiles in milliseconds.
    /// </summary>
    void Finish()
    {
        if (frameMs.Count == 0) frameMs.Add(Time.unscaledDeltaTime * 1000f);
        var frameTimesInOrder = frameMs.ToArray();
        var gpuTimesInOrder = gpuMs.ToArray();
        frameMs.Sort();
        gpuMs.Sort();
        int n = frameMs.Count, hitches = 0;
        float sum = 0f, gpuSum = 0f;
        foreach (var ms in frameMs) { sum += ms; if (ms > 100f) hitches++; }
        foreach (var ms in gpuMs) gpuSum += ms;
        float gpuAverage = gpuMs.Count > 0 ? gpuSum / gpuMs.Count : 0f;
        var hdrp = GraphicsSettings.currentRenderPipeline as HDRenderPipelineAsset;

        var result = new Result
        {
            map = mapTag,
            resolution = Screen.width + "x" + Screen.height,
            frameCap = Application.targetFrameRate,
            frames = n,
            avgFps = 1000f / (sum / n),
            medianFps = 1000f / frameMs[n / 2],
            lowFps1pct = 1000f / frameMs[Mathf.Min(n - 1, (int)(n * 0.99f))],
            lowFps01pct = 1000f / frameMs[Mathf.Min(n - 1, (int)(n * 0.999f))],
            hitchesOver100ms = hitches,
            gpuFrameMs = gpuAverage,
            estGpuLimitedFps = gpuAverage > 0 ? 1000f / gpuAverage : 0f,
            drawCalls = (int)drawCalls.LastValue,
            setPassCalls = (int)setPass.LastValue,
            batches = (int)batches.LastValue,
            triangles = triangles.LastValue,
            vertices = vertices.LastValue,
            gfxDriverMemoryMB = Profiler.GetAllocatedMemoryForGraphicsDriver() / (1024f * 1024f),
            gpu = SystemInfo.graphicsDeviceName,
            graphicsApi = SystemInfo.graphicsDeviceType.ToString(),
            gpuSupportsRayTracing = SystemInfo.supportsRayTracing,
            hdrpAssetRayTracing = hdrp != null && hdrp.currentPlatformRenderPipelineSettings.supportRayTracing,
            giMode = GiMode(),
            aoRayTraced = AoRayTraced(),
            areaLights = fixtureLights.Count,
            antialiasing = GetComponent<HDAdditionalCameraData>().antialiasing.ToString(),
            frameMsMean = sum / n,
            frameMsP25 = Percentile(frameMs, 0.25f),
            frameMsMedian = Percentile(frameMs, 0.5f),
            frameMsP75 = Percentile(frameMs, 0.75f),
            frameMsP95 = Percentile(frameMs, 0.95f),
            frameMsP99 = Percentile(frameMs, 0.99f),
            gpuMsP25 = Percentile(gpuMs, 0.25f),
            gpuMsMedian = Percentile(gpuMs, 0.5f),
            gpuMsP75 = Percentile(gpuMs, 0.75f),
            gpuMsP95 = Percentile(gpuMs, 0.95f),
            gpuMsP99 = Percentile(gpuMs, 0.99f),
            frameTimesMs = frameTimesInOrder,
            gpuTimesMs = gpuTimesInOrder,
        };
        File.WriteAllText(outPath, JsonUtility.ToJson(result, true));
        Application.Quit();
    }

    /// <summary>
    /// Reads a percentile from a sorted list of times.
    /// </summary>
    /// <param name="sorted">The times, sorted from shortest to longest.</param>
    /// <param name="fraction">The percentile as a fraction, such as 0.95 for the 95th percentile.</param>
    /// <returns>The time at that percentile, or 0 when the list is empty.</returns>
    static float Percentile(List<float> sorted, float fraction)
    {
        if (sorted.Count == 0) return 0f;
        return sorted[Mathf.Min(sorted.Count - 1, (int)(sorted.Count * fraction))];
    }

    /// <summary>
    /// Reads the global illumination setting from the scene's volume, as proof of what really ran.
    /// </summary>
    /// <returns>On or off followed by the tracing mode, such as on RayTracing, or none without a GI setting.</returns>
    string GiMode()
    {
        foreach (var volume in FindObjectsByType<Volume>(FindObjectsSortMode.None))
            if (volume.sharedProfile != null && volume.sharedProfile.TryGet(out GlobalIllumination gi))
                return (gi.enable.value ? "on " : "off ") + gi.tracing.value;
        return "none";
    }

    /// <summary>
    /// Reads from the scene's volume whether ambient occlusion is ray traced.
    /// </summary>
    /// <returns>True when the volume's ambient occlusion uses ray tracing.</returns>
    bool AoRayTraced()
    {
        foreach (var volume in FindObjectsByType<Volume>(FindObjectsSortMode.None))
            if (volume.sharedProfile != null && volume.sharedProfile.TryGet(out ScreenSpaceAmbientOcclusion ao))
                return ao.rayTracing.value;
        return false;
    }

    [System.Serializable] class Result
    {
        public string map, resolution, gpu, graphicsApi, giMode, antialiasing;
        public bool gpuSupportsRayTracing, hdrpAssetRayTracing, aoRayTraced;
        public int frames, frameCap, hitchesOver100ms, drawCalls, setPassCalls, batches, areaLights;
        public float avgFps, medianFps, lowFps1pct, lowFps01pct, gpuFrameMs, estGpuLimitedFps, gfxDriverMemoryMB;
        public float frameMsMean, frameMsP25, frameMsMedian, frameMsP75, frameMsP95, frameMsP99;
        public float gpuMsP25, gpuMsMedian, gpuMsP75, gpuMsP95, gpuMsP99;
        public float[] frameTimesMs, gpuTimesMs;
        public long triangles, vertices;
    }

    float yaw, pitch;
    CharacterController body;

    /// <summary>
    /// Sets up walk mode. Restores the view carried over from the other lighting scene, adds
    /// colliders to the walls and pillars, makes the body that bumps into them and locks the mouse,
    /// so it turns the view instead of moving a pointer.
    /// </summary>
    void StartWalk()
    {
        // Back from the other lighting scene with the same place, view, display and overhead state
        if (carried != null)
        {
            transform.position = carried.position;
            yaw = carried.yaw;
            pitch = carried.pitch;
            ShowDisplay(carried.display);
            startOverhead = carried.overhead;
            carried = null;
        }
        else yaw = transform.eulerAngles.y;
        transform.rotation = Quaternion.Euler(pitch, yaw, 0f);

        // Colliders on the walls and pillars of every display, hidden ones included, so you cannot
        // walk through them whichever display is shown
        foreach (var meshFilter in FindObjectsByType<MeshFilter>(FindObjectsInactive.Include, FindObjectsSortMode.None))
            if (meshFilter.name.Contains("walls") || meshFilter.name.Contains("pillars"))
                meshFilter.gameObject.AddComponent<MeshCollider>();
        // A body for the camera, 1.7 m tall with a 0.3 m radius and the eyes near the top. It is its own
        // object that only moves and never turns. Unity turns a CharacterController's center offset with
        // its object, so on the camera itself, looking down swung the body behind the camera and let
        // the camera pass through walls. The camera follows it each frame.
        body = new GameObject("WalkBody").AddComponent<CharacterController>();
        body.transform.position = transform.position;
        body.radius = 0.3f;
        body.height = 1.7f;
        body.center = new Vector3(0f, 0.85f - EyeHeight, 0f);
        Cursor.lockState = CursorLockMode.Locked;
        Cursor.visible = false;
        if (startOverhead) ToggleOverhead();
    }

    /// <summary>
    /// One frame of walk mode. Handles the Esc, V and O keys, then turns the view with the mouse and
    /// moves the body with the keyboard. The overhead view stays still. The mouse looks up and down
    /// but not past straight up or down. WASD or the arrow keys move along the floor in the direction
    /// you face, at 3 meters per second or 8 with Shift. The floor is flat, so no gravity is needed.
    /// </summary>
    void Walk()
    {
        CountFrame();
        if (Input.GetKeyDown(KeyCode.Escape)) { Application.Quit(); return; }
        if (Input.GetKeyDown(KeyCode.V)) NextDisplay();
        if (Input.GetKeyDown(KeyCode.O)) ToggleOverhead();
        if (overhead) return;
        yaw += Input.GetAxis("Mouse X") * 2f;
        pitch = Mathf.Clamp(pitch - Input.GetAxis("Mouse Y") * 2f, -85f, 85f);
        transform.rotation = Quaternion.Euler(pitch, yaw, 0f);
        var input = new Vector3(Input.GetAxisRaw("Horizontal"), 0f, Input.GetAxisRaw("Vertical"));
        var move = Quaternion.Euler(0f, yaw, 0f) * Vector3.ClampMagnitude(input, 1f);
        float pace = Input.GetKey(KeyCode.LeftShift) ? 8f : 3f;
        body.Move(move * pace * Time.deltaTime);
        transform.position = body.transform.position;
    }

    int countedFrames;
    float countedTime, countedGpuMs, shownFps, shownFrameMs, shownGpuMs;
    GUIStyle counterStyle;

    /// <summary>
    /// Averaged over half a second, so the numbers are readable instead of changing every frame
    /// </summary>
    void CountFrame()
    {
        countedFrames++;
        countedTime += Time.unscaledDeltaTime;
        FrameTimingManager.CaptureFrameTimings();
        if (FrameTimingManager.GetLatestTimings(1, timing) == 1) countedGpuMs += (float)timing[0].gpuFrameTime;
        if (countedTime < 0.5f) return;
        shownFps = countedFrames / countedTime;
        shownFrameMs = 1000f * countedTime / countedFrames;
        shownGpuMs = countedGpuMs / countedFrames;
        countedFrames = 0; countedTime = 0f; countedGpuMs = 0f;
    }

    /// <summary>
    /// Called by Unity to draw on-screen text. In walk mode it shows the frame rate, and a second line
    /// says which display and lighting V has switched to.
    /// </summary>
    void OnGUI()
    {
        if (!walk) return;
        if (counterStyle == null) counterStyle = new GUIStyle(GUI.skin.label) { fontSize = 22, fontStyle = FontStyle.Bold };
        Label(10, $"{shownFps:0} FPS   {shownFrameMs:0.0} ms   GPU {shownGpuMs:0.0} ms");
        if (displays.Count > 0)
            Label(42, $"V: {displayNames[shownDisplay]}, {(InBakedScene ? "baked" : "realtime")} lighting");
    }

    /// <summary>
    /// White text with a dark copy one pixel off, so it reads on any background
    /// </summary>
    /// <param name="y">The text's distance from the top of the screen in pixels.</param>
    /// <param name="text">The text to show.</param>
    void Label(float y, string text)
    {
        counterStyle.normal.textColor = Color.black;
        GUI.Label(new Rect(13, y + 1, 800, 40), text, counterStyle);
        counterStyle.normal.textColor = Color.white;
        GUI.Label(new Rect(12, y, 800, 40), text, counterStyle);
    }

    // The display variants of the composed USD stage, as placed in the scene by MapBuilder
    static readonly string[] displayNames = { "textured", "materials" };
    readonly List<GameObject> displays = new List<GameObject>();
    int shownDisplay;
    bool overhead;

    /// <summary>
    /// Finds the scene's display objects, named &lt;tag&gt; and &lt;tag&gt;_materials, in the order of displayNames.
    /// </summary>
    void FindDisplays()
    {
        var roots = SceneManager.GetActiveScene().GetRootGameObjects();
        foreach (var name in displayNames)
            foreach (var root in roots)
                if (root.name == (name == "textured" ? mapTag : $"{mapTag}_{name}")) displays.Add(root);
    }

    /// <summary>
    /// Show one display by name, hide the others
    /// </summary>
    /// <param name="name">The display to show, textured or materials. An unknown name changes nothing.</param>
    void ShowDisplay(string name)
    {
        int index = System.Array.IndexOf(displayNames, name);
        if (index < 0 || index >= displays.Count) return;
        shownDisplay = index;
        for (int i = 0; i < displays.Count; i++) displays[i].SetActive(i == shownDisplay);
    }

    /// <summary>
    /// V steps through textured, materials, baked lighting and back to textured. Baked lighting is its
    /// own scene, &lt;tag&gt;_baked, made by LightBaking.cs with the textured display only. So that step
    /// loads it, and the next V loads the realtime scene again. Maps without a baked scene skip that step.
    /// </summary>
    void NextDisplay()
    {
        if (InBakedScene) SwitchScene(mapTag, "textured");
        else if (shownDisplay + 1 < displays.Count) ShowDisplay(displayNames[shownDisplay + 1]);
        else if (Application.CanStreamedLevelBeLoaded(mapTag + "_baked")) SwitchScene(mapTag + "_baked", "textured");
        else ShowDisplay(displayNames[0]);
    }

    /// <summary>
    /// True when the open scene is the baked lighting copy of the map.
    /// </summary>
    bool InBakedScene => SceneManager.GetActiveScene().name.EndsWith("_baked");

    /// <summary>
    /// What walk mode keeps across a scene switch. It is static, because the scene's objects are replaced.
    /// </summary>
    class Carried { public Vector3 position; public float yaw, pitch; public string display; public bool overhead; }
    static Carried carried;

    /// <summary>
    /// Loads another scene of the same map and remembers where the camera was, so walk mode picks up
    /// from the same place.
    /// </summary>
    /// <param name="scene">The scene to load, such as markov_121_101_baked.</param>
    /// <param name="display">The display to show in the new scene.</param>
    void SwitchScene(string scene, string display)
    {
        carried = new Carried { position = body.transform.position, yaw = yaw, pitch = pitch, display = display, overhead = overhead };
        SceneManager.LoadScene(scene);
    }

    /// <summary>
    /// Look straight down on the whole map with an orthographic camera, or go back to walking
    /// </summary>
    void ToggleOverhead()
    {
        var cam = GetComponent<Camera>();
        overhead = !overhead;
        if (overhead)
        {
            var bounds = new Bounds(transform.position, Vector3.zero);
            foreach (var r in displays[shownDisplay].GetComponentsInChildren<Renderer>()) bounds.Encapsulate(r.bounds);
            cam.orthographic = true;
            cam.orthographicSize = Mathf.Max(bounds.extents.x, bounds.extents.z) * 1.05f;
            transform.SetPositionAndRotation(bounds.center + Vector3.up * 150f, Quaternion.Euler(90f, 0f, 0f));
        }
        else
        {
            cam.orthographic = false;
            transform.SetPositionAndRotation(body.transform.position, Quaternion.Euler(pitch, yaw, 0f));
        }
    }
}
