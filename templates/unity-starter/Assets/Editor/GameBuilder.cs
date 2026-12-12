using System;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

// Builds the game's scene from code. Run it with:
//   & "<Unity.exe>" -batchmode -projectPath "<project>" -executeMethod GameBuilder.BuildScene -logFile "<project>\scene.log"
// Change BuildLevel() to make your game. The helpers below (materials, boxes, models from Blender, the player,
// pickups, hazards) are safe to reuse. Never add [InitializeOnLoad] attributes to these methods.
public static class GameBuilder
{
    public const string ScenePath = "Assets/Scenes/Main.unity";

    public static void BuildScene()
    {
        try
        {
            EnsureFolder("Assets/Materials");
            EnsureFolder("Assets/Scenes");
            EnsureFolder("Assets/Models");
            var scene = EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
            BuildLevel();
            EditorSceneManager.SaveScene(scene, ScenePath);
            EditorBuildSettings.scenes = new[] { new EditorBuildSettingsScene(ScenePath, true) };
            AssetDatabase.SaveAssets();
            Debug.Log("GAMEBUILDER: scene saved to " + ScenePath);
            EditorApplication.Exit(0);
        }
        catch (Exception error)
        {
            Debug.LogError("GAMEBUILDER FAILED: " + error);
            EditorApplication.Exit(1);
        }
    }

    // ----- the level: change this part -----
    static void BuildLevel()
    {
        var ground = MakeMaterial("Ground", new Color(0.33f, 0.55f, 0.3f));
        var wall = MakeMaterial("Wall", new Color(0.45f, 0.42f, 0.5f));
        var gold = MakeMaterial("Gold", new Color(1f, 0.78f, 0.25f), metallic: 0.9f, smoothness: 0.7f);
        var danger = MakeMaterial("Danger", new Color(0.85f, 0.15f, 0.2f));
        var hero = MakeMaterial("Player", new Color(0.25f, 0.5f, 0.95f));

        Box("Ground", new Vector3(0, -0.5f, 0), new Vector3(40, 1, 40), ground);
        Box("Wall North", new Vector3(0, 1, 20), new Vector3(40, 3, 1), wall);
        Box("Wall South", new Vector3(0, 1, -20), new Vector3(40, 3, 1), wall);
        Box("Wall East", new Vector3(20, 1, 0), new Vector3(1, 3, 40), wall);
        Box("Wall West", new Vector3(-20, 1, 0), new Vector3(1, 3, 40), wall);
        Box("Platform", new Vector3(8, 0.5f, 8), new Vector3(4, 1, 4), wall);

        var player = AddPlayer(new Vector3(0, 1, -8), hero);
        AddCamera(player);

        Vector3[] spots = { new Vector3(-10, 1, -10), new Vector3(10, 1, -12), new Vector3(-12, 1, 10),
                            new Vector3(8, 2, 8), new Vector3(0, 1, 12) };
        // Uses Assets/Models/Pickup.glb (a Blender model with its colours) when it exists, else gold spheres.
        foreach (var spot in spots) AddPickup(spot, "Assets/Models/Pickup.glb", gold);

        AddHazard(new Vector3(-6, 1, 0), new Vector3(6, 1, 0), danger);
        AddHazard(new Vector3(-14, 1, 4), new Vector3(-14, 1, -4), danger);

        var manager = new GameObject("GameManager").AddComponent<GameManager>();
        manager.title = PlayerSettings.productName;
        manager.goal = spots.Length;
        manager.timeLimit = 60f;
    }

    // ----- helpers -----
    public static void EnsureFolder(string path)
    {
        if (AssetDatabase.IsValidFolder(path)) return;
        string parent = Path.GetDirectoryName(path).Replace('\\', '/');
        EnsureFolder(parent);
        AssetDatabase.CreateFolder(parent, Path.GetFileName(path));
    }

    // Saved as an asset so the build keeps the shader. Built-in render pipeline: Standard shader.
    public static Material MakeMaterial(string name, Color color, float metallic = 0f, float smoothness = 0.3f)
    {
        string path = $"Assets/Materials/{name}.mat";
        var material = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (material == null)
        {
            material = new Material(Shader.Find("Standard"));
            AssetDatabase.CreateAsset(material, path);
        }
        material.color = color;
        material.SetFloat("_Metallic", metallic);
        material.SetFloat("_Glossiness", smoothness);
        EditorUtility.SetDirty(material);
        return material;
    }

    public static GameObject Box(string name, Vector3 position, Vector3 size, Material material)
    {
        var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
        box.name = name;
        box.transform.position = position;
        box.transform.localScale = size;
        box.GetComponent<Renderer>().sharedMaterial = material;
        return box;
    }

    // A .glb from Blender (needs com.unity.cloud.gltfast in Packages/manifest.json). Keeps its own materials.
    // Returns null when the file isn't there. With collider, adds a BoxCollider fitted to the model.
    public static GameObject AddModel(string assetPath, Vector3 position, float scale = 1f, bool collider = true,
                                      bool trigger = false)
    {
        var model = AssetDatabase.LoadAssetAtPath<GameObject>(assetPath);
        if (model == null) return null;
        var instance = (GameObject)PrefabUtility.InstantiatePrefab(model);
        instance.transform.position = position;
        instance.transform.localScale = Vector3.one * scale;
        if (collider) FitCollider(instance, trigger);
        return instance;
    }

    public static BoxCollider FitCollider(GameObject root, bool trigger)
    {
        var renderers = root.GetComponentsInChildren<Renderer>();
        var box = root.AddComponent<BoxCollider>();
        box.isTrigger = trigger;
        if (renderers.Length == 0) return box;
        Bounds bounds = renderers[0].bounds;
        foreach (var renderer in renderers) bounds.Encapsulate(renderer.bounds);
        box.center = root.transform.InverseTransformPoint(bounds.center);
        Vector3 size = root.transform.InverseTransformVector(bounds.size);
        box.size = new Vector3(Mathf.Abs(size.x), Mathf.Abs(size.y), Mathf.Abs(size.z));
        return box;
    }

    public static GameObject AddPlayer(Vector3 position, Material material)
    {
        var player = GameObject.CreatePrimitive(PrimitiveType.Capsule);
        player.name = "Player";
        UnityEngine.Object.DestroyImmediate(player.GetComponent<CapsuleCollider>());
        player.transform.position = position;
        player.GetComponent<Renderer>().sharedMaterial = material;
        var controller = player.AddComponent<CharacterController>();
        controller.height = 2f;
        controller.radius = 0.5f;
        player.AddComponent<PlayerController>();
        return player;
    }

    public static void AddCamera(GameObject target)
    {
        var camera = Camera.main != null ? Camera.main.gameObject : new GameObject("Main Camera", typeof(Camera));
        camera.tag = "MainCamera";
        camera.transform.position = target.transform.position + new Vector3(0, 5, -9);
        camera.transform.LookAt(target.transform);
        var follow = camera.GetComponent<FollowCamera>();
        if (follow == null) follow = camera.AddComponent<FollowCamera>();
        follow.target = target.transform;
    }

    public static GameObject AddPickup(Vector3 position, string modelPath, Material fallback)
    {
        var pickup = AddModel(modelPath, position, 1f, collider: true, trigger: true);
        if (pickup == null)
        {
            pickup = GameObject.CreatePrimitive(PrimitiveType.Sphere);
            pickup.transform.position = position;
            pickup.transform.localScale = Vector3.one * 0.8f;
            pickup.GetComponent<Renderer>().sharedMaterial = fallback;
            pickup.GetComponent<Collider>().isTrigger = true;
        }
        pickup.name = "Pickup";
        pickup.AddComponent<Pickup>();
        return pickup;
    }

    public static GameObject AddHazard(Vector3 from, Vector3 to, Material material)
    {
        var hazard = GameObject.CreatePrimitive(PrimitiveType.Cube);
        hazard.name = "Hazard";
        hazard.transform.position = from;
        hazard.GetComponent<Renderer>().sharedMaterial = material;
        hazard.GetComponent<Collider>().isTrigger = true;
        var body = hazard.AddComponent<Rigidbody>();
        body.isKinematic = true;  // a moving trigger needs a kinematic Rigidbody to be noticed reliably
        var script = hazard.AddComponent<Hazard>();
        script.patrols = from != to;
        script.patrolTo = to;
        return hazard;
    }
}
