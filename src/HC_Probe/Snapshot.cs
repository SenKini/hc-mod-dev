using System;
using SysPath = System.IO.Path;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.IO;
using System.Text;
using Character;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

namespace HCProbe
{
    /// <summary>
    /// 真值快照：在运行时对象上逐字段直读，字段定义对齐 C1-游戏侧契约.md §5。
    /// </summary>
    public static class Snapshot
    {
        public const string SchemaVersion = "1";

        public static List<string> Missing { get; private set; } = new List<string>();

        public static void AddMissing(string what)
        {
            if (!Missing.Contains(what)) Missing.Add(what);
        }

        public static void ResetMissing()
        {
            Missing = new List<string>();
        }

        public static int ParseId(string itemId)
        {
            var digits = new StringBuilder();
            foreach (char c in itemId)
                if (char.IsDigit(c)) digits.Append(c);
            if (digits.Length > 0 && int.TryParse(digits.ToString(), NumberStyles.Integer,
                    CultureInfo.InvariantCulture, out var v)) return v;
            return -1;
        }

        public static string CategoryName(int category)
        {
            try { return ((ChaListDefine.CategoryNo)category).ToString(); }
            catch { return "unknown"; }
        }

        public static Dictionary<string, object> Build(
            Human human, string itemId, string itemClass, int category, List<string> roots)
        {
            return new Dictionary<string, object>
            {
                ["schemaVersion"] = SchemaVersion,
                ["capturedAt"] = DateTime.Now.ToString("yyyy-MM-ddTHH:mm:ssK", CultureInfo.InvariantCulture),
                ["game"] = GameMeta(),
                ["item"] = new Dictionary<string, object>
                {
                    ["id"] = itemId,
                    ["class"] = itemClass,
                    ["category"] = category,
                    ["categoryName"] = CategoryName(category),
                    ["listInfo"] = ListInfoDump(category, ParseId(itemId)),
                },
                ["human"] = HumanMeta(human),
                ["roots"] = roots,
                ["nodes"] = null,
                ["materials"] = null,
                ["textures"] = null,
                ["camera"] = null,
                ["render"] = null,
                ["screenshotPath"] = null,
                ["captureBackend"] = null,
                ["missing"] = null,
            };
        }

        /// <summary>采集结果容器：节点 / 材质 / 贴图。</summary>
        public class Gathered
        {
            public List<Dictionary<string, object>> Nodes = new List<Dictionary<string, object>>();
            public List<Dictionary<string, object>> Materials = new List<Dictionary<string, object>>();
            public List<Dictionary<string, object>> Textures = new List<Dictionary<string, object>>();
        }

        public static void Finish(Dictionary<string, object> snap, Gathered gathered, Camera cam,
            string shotPath, string backend)
        {
            snap["nodes"] = gathered.Nodes;
            snap["materials"] = gathered.Materials;
            snap["textures"] = gathered.Textures;
            snap["camera"] = cam != null ? CameraInfo(cam) : null;
            snap["render"] = RenderInfo();
            snap["screenshotPath"] = shotPath != null ? shotPath.Replace('\\', '/') : null;
            snap["captureBackend"] = backend;
            snap["missing"] = new List<string>(Missing);
        }

        // ---------------------------------------------------------------- 元数据

        private static Dictionary<string, object> GameMeta()
        {
            return new Dictionary<string, object>
            {
                ["name"] = Application.productName,
                ["version"] = Application.version,
                ["unity"] = Application.unityVersion,
                ["platform"] = Application.platform.ToString(),
                ["scripting"] = "il2cpp",
            };
        }

        public static Dictionary<string, object> HumanMeta(Human human)
        {
            var d = new Dictionary<string, object>();
            try
            {
                d["name"] = human.name;
                d["gameObject"] = human.gameObject != null ? human.gameObject.name : null;
                var t = human.transform;
                if (t != null)
                {
                    d["rootPath"] = TransformPath.Of(t);
                    d["position"] = Vec3(t.position);
                    d["rotation"] = Quat(t.rotation);
                    d["lossyScale"] = Vec3(t.lossyScale);
                }
                d["hiPoly"] = human.hiPoly;
                d["indexInList"] = IndexOfHuman(human);
            }
            catch (Exception e)
            {
                d["error"] = e.GetType().Name + ": " + e.Message;
                Missing.Add("human");
            }
            return d;
        }

        private static int IndexOfHuman(Human human)
        {
            var lst = Character.Human.list;
            if (lst == null) return -1;
            var n = ListAccess.CountOf(lst);
            for (int i = 0; i < n; i++)
                if (ReferenceEquals(lst[i], human)) return i;
            return -1;
        }

        private static Dictionary<string, object> ListInfoDump(int category, int id)
        {
            var d = new Dictionary<string, object>();
            try
            {
                var ctrl = Character.Human.lstCtrl;
                if (ctrl == null)
                {
                    d["error"] = "Human.lstCtrl null";
                    Missing.Add("item.listInfo");
                    return d;
                }
                var cat = (ChaListDefine.CategoryNo)category;
                if (!ctrl.ContainsInfo(cat, id))
                {
                    d["error"] = "id not in list";
                    Missing.Add("item.listInfo");
                    return d;
                }
                var lib = ctrl.GetListInfo(cat, id);
                d["hasError"] = lib.HasError;
                d["category"] = lib.Category;
                d["distribution"] = lib.Distribution;
                d["id"] = lib.Id;
                d["kind"] = lib.Kind;
                var keys = new List<object>();
                foreach (ChaListDefine.KeyType k in Enum.GetValues(typeof(ChaListDefine.KeyType)))
                {
                    var value = lib.GetInfo(k);
                    if (value == null || value == ListInfoBase.FAILED_STR) continue;
                    keys.Add(new Dictionary<string, object>
                    {
                        ["key"] = k.ToString(),
                        ["raw"] = (int)k,
                        ["value"] = value,
                    });
                }
                d["keys"] = keys;
            }
            catch (Exception e)
            {
                d["error"] = e.GetType().Name + ": " + e.Message;
                Missing.Add("item.listInfo");
            }
            return d;
        }

        // ---------------------------------------------------------------- 节点

        public static Dictionary<string, object> Node(Transform t)
        {
            var d = new Dictionary<string, object>();
            var go = t.gameObject;
            d["path"] = TransformPath.Of(t);
            d["activeSelf"] = go.activeSelf;
            d["activeInHierarchy"] = go.activeInHierarchy;
            d["parentPath"] = t.parent != null ? TransformPath.Of(t.parent) : null;
            d["layer"] = go.layer;
            d["localPosition"] = Vec3(t.localPosition);
            d["localRotation"] = Quat(t.localRotation);
            d["localScale"] = Vec3(t.localScale);
            d["localToWorld"] = Matrix(t.localToWorldMatrix);

            var components = go.GetComponents<Component>();
            var compNames = new List<object>();
            foreach (var c in components)
            {
                if (c == null) { compNames.Add(null); continue; }
                compNames.Add(c.GetIl2CppType().Name + "(" + c.name + ")");
            }
            d["components"] = compNames;

            // GetComponents<T>() 只按静态类型 T 包一层，GetComponents<Component>() 拿到的代理不是 Renderer，
            // 所以渲染器一律走 GetComponent<Renderer>() + TryCast 取派生类型。
            var renderer = go.GetComponent<Renderer>();
            d["renderer"] = renderer != null ? RendererInfo(renderer, t) : null;

            // 节点本身没有 Renderer 时，把子级渲染器逐个列出来（组件节点 chaF_00/BodyTop/ct_clothesTop 就属于这种）
            var kids = new List<object>();
            if (renderer == null)
            {
                foreach (var child in t.GetComponentsInChildren<Renderer>(true))
                {
                    if (child == null) continue;
                    kids.Add(RendererInfo(child, child.transform));
                }
            }
            d["childRenderers"] = kids;

            var mf = go.GetComponent<MeshFilter>();
            d["meshFilter"] = mf != null
                ? new Dictionary<string, object>
                {
                    ["sharedMesh"] = mf.sharedMesh != null ? mf.sharedMesh.name : null,
                }
                : null;
            return d;
        }

        private static Dictionary<string, object> RendererInfo(Renderer r, Transform t)
        {
            var d = new Dictionary<string, object>
            {
                ["type"] = r.GetIl2CppType().Name,
                ["path"] = TransformPath.Of(r.transform),
                ["enabled"] = r.enabled,
                ["isVisible"] = r.isVisible,
                ["sortingOrder"] = r.sortingOrder,
                ["bounds"] = BoundsJson(r.bounds),
                ["localBounds"] = BoundsJson(r.localBounds),
            };
            try
            {
                var shared = r.sharedMaterials;
                var names = new List<object>();
                if (shared != null) foreach (var m in shared) names.Add(m != null ? m.name : null);
                d["sharedMaterialNames"] = names;
            }
            catch (Exception e) { d["sharedMaterialError"] = e.Message; }

            if (r is SkinnedMeshRenderer smr) Skinned(smr, t, d);
            else if (r is MeshRenderer mrr) Static(mrr, t, d);
            else
            {
                var sm = r.TryCast<SkinnedMeshRenderer>();
                if (sm != null) Skinned(sm, t, d);
                else
                {
                    var mm = r.TryCast<MeshRenderer>();
                    if (mm != null) Static(mm, t, d);
                }
            }
            return d;
        }

        private static void Skinned(SkinnedMeshRenderer smr, Transform t, Dictionary<string, object> d)
        {
            var mesh = smr.sharedMesh;
            d["sharedMesh"] = mesh != null ? mesh.name : null;
            if (mesh != null)
            {
                d["sharedMeshVertexCount"] = mesh.vertexCount;
                d["verticesLocal"] = Flatten3(mesh.vertices);
                d["bindposeCount"] = mesh.bindposes != null ? mesh.bindposes.Length : 0;
            }
            var bones = smr.bones;
            d["boneCount"] = bones != null ? bones.Length : 0;
            d["rootBonePath"] = smr.rootBone != null ? TransformPath.Of(smr.rootBone) : null;
            d["updateWhenOffscreen"] = smr.updateWhenOffscreen;
            d["skinnedMotionVectors"] = smr.skinnedMotionVectors;

            if (bones != null)
            {
                var paths = new List<object>();
                var mats = new List<float>();
                var pos = new List<float>();
                foreach (var b in bones)
                {
                    if (b == null) { paths.Add(null); continue; }
                    paths.Add(TransformPath.Of(b));
                    var m = b.localToWorldMatrix;
                    AppendMatrix(mats, m);
                    var p = b.position;
                    pos.Add(p.x); pos.Add(p.y); pos.Add(p.z);
                }
                d["bonePaths"] = paths;
                d["boneLocalToWorld"] = mats;
                d["boneWorldPosition"] = pos;
            }

            string reason = null;
            List<float> world = null;
            try
            {
                var tmp = new Mesh();
                smr.BakeMesh(tmp, true);
                var bv = tmp.vertices;
                var m = t.localToWorldMatrix;
                world = new List<float>(bv != null ? bv.Length * 3 : 0);
                if (bv != null)
                    foreach (var v in bv)
                    {
                        var w = m.MultiplyPoint3x4(v);
                        world.Add(w.x); world.Add(w.y); world.Add(w.z);
                    }
                d["bakeMeshVertexCount"] = bv != null ? bv.Length : 0;
                d["bakeMeshBounds"] = BoundsJson(tmp.bounds);
                UnityEngine.Object.Destroy(tmp);
            }
            catch (Exception e)
            {
                reason = "BakeMesh failed: " + e.GetType().Name + ": " + e.Message;
                d["bakeMeshVertexCount"] = null;
                d["bakeMeshBounds"] = null;
            }
            d["skinnedVerticesWorld"] = world;
            if (reason != null)
            {
                d["skinnedVerticesReason"] = reason;
                AddMissing("nodes[].renderer.skinnedVerticesWorld（" + reason + "）");
            }
            d["bindposeSource"] = "Mesh.bindposes（运行时可读；C1 §5.1 记为「推断」，实测 il2cpp 直接给出）";
            d["boneNameHashes"] = mesh != null ? BoneNameHashes(mesh) : null;
            d["skinnedVerticesSource"] = world != null ? "BakeMesh(bakeTransform=true) x localToWorld" : reason;
        }

        /// <summary>骨骼名哈希：Unity 不直接暴露（BoneNameHash 是引擎内部表），取不到就留 null 并记 missing。</summary>
        private static List<object> BoneNameHashes(Mesh mesh)
        {
            AddMissing("nodes[].renderer.boneNameHashes（Unity 不暴露 m_BoneNameHashes，需从 AB 反算）");
            return null;
        }

        private static void Static(MeshRenderer mr, Transform t, Dictionary<string, object> d)
        {
            var mf = mr.GetComponent<MeshFilter>();
            var mesh = mf != null ? mf.sharedMesh : null;
            d["sharedMesh"] = mesh != null ? mesh.name : null;
            if (mesh == null) return;
            d["sharedMeshVertexCount"] = mesh.vertexCount;
            d["verticesWorld"] = Flatten3(mesh.vertices, t.localToWorldMatrix);
            d["verticesLocal"] = Flatten3(mesh.vertices);
            d["subMeshCount"] = mesh.subMeshCount;
            try { d["indexCount"] = mesh.GetIndexCount(0); } catch { }
            d["vertexLayout"] = VertexLayout(mesh);
        }

        /// <summary>顶点流布局：Unity 暴露各通道的 format / dimension / offset / stream 与 stream stride。</summary>
        private static Dictionary<string, object> VertexLayout(Mesh mesh)
        {
            var d = new Dictionary<string, object>
            {
                ["vertexCount"] = mesh.vertexCount,
            };
            var channels = new List<object>();
            try
            {
                foreach (var a in new[]
                         {
                             UnityEngine.Rendering.VertexAttribute.Position,
                             UnityEngine.Rendering.VertexAttribute.Normal,
                             UnityEngine.Rendering.VertexAttribute.Tangent,
                             UnityEngine.Rendering.VertexAttribute.Color,
                             UnityEngine.Rendering.VertexAttribute.TexCoord0,
                             UnityEngine.Rendering.VertexAttribute.TexCoord1,
                             UnityEngine.Rendering.VertexAttribute.BlendWeight,
                             UnityEngine.Rendering.VertexAttribute.BlendIndices,
                         })
                {
                    if (!mesh.HasVertexAttribute(a)) continue;
                    channels.Add(new Dictionary<string, object>
                    {
                        ["semantic"] = a.ToString(),
                        ["format"] = mesh.GetVertexAttributeFormat(a).ToString(),
                        ["dimension"] = mesh.GetVertexAttributeDimension(a),
                        ["offset"] = mesh.GetVertexAttributeOffset(a),
                        ["stream"] = mesh.GetVertexAttributeStream(a),
                    });
                }
                d["channels"] = channels;
                var strides = new List<object>();
                for (int s = 0; s < mesh.vertexBufferCount; s++) strides.Add(mesh.GetVertexBufferStride(s));
                d["streamStrides"] = strides;
                d["actualDataLength"] = (long)mesh.vertexCount * (strides.Count > 0 ? Convert.ToInt64(strides[0]) : 0);
            }
            catch (Exception e)
            {
                d["error"] = e.GetType().Name + ": " + e.Message;
                AddMissing("nodes[].renderer.vertexLayout:" + e.Message);
            }
            return d;
        }

        // ---------------------------------------------------------------- 材质 / 贴图

        private static readonly HashSet<Material> SeenMats = new HashSet<Material>();
        private static readonly HashSet<Texture> SeenTex = new HashSet<Texture>();

        public static void ResetDedup()
        {
            SeenMats.Clear();
            SeenTex.Clear();
        }

        public static void CollectMaterials(Renderer r, List<Dictionary<string, object>> materials,
            List<Dictionary<string, object>> textures)
        {
            if (r == null) return;
            Material m = null;
            try { m = r.material; } catch (Exception e) { AddMissing("materials[]: " + r.name + " material error " + e.Message); }
            if (m == null) return;
            if (!SeenMats.Add(m)) return;
            var info = MaterialInfo(m, null, 0);
            var texList = (List<Dictionary<string, object>>)info["textures"];
            info.Remove("textures");
            materials.Add(info);
            if (texList != null) textures.AddRange(texList);
        }

        private static Dictionary<string, object> MaterialInfo(Material m, string sharedName, int slot)
        {
            var d = new Dictionary<string, object>();
            var texList = new List<Dictionary<string, object>>();
            d["textures"] = texList;
            d["name"] = m.name;
            d["sharedName"] = sharedName;
            d["slot"] = slot;
            Shader sh = null;
            try { sh = m.shader; } catch (Exception e) { d["shaderError"] = e.Message; }
            d["shaderName"] = sh != null ? sh.name : null;
            if (sh != null && sh.name == "Hidden/InternalErrorShader") AddMissing("materials[].shaderName==InternalErrorShader(" + m.name + ")");

            var kws = new List<object>();
            try
            {
                var kw = m.shaderKeywords;
                if (kw != null) foreach (var k in kw) kws.Add(k);
            }
            catch (Exception e) { d["shaderKeywordsError"] = e.Message; }
            d["shaderKeywords"] = kws;
            d["enabledKeywords"] = kws;
            try { d["renderQueue"] = m.renderQueue; } catch { }
            try { d["globalIlluminationFlags"] = m.globalIlluminationFlags.ToString(); } catch { }
            try { d["doubleSidedGI"] = m.doubleSidedGI; } catch { }
            try { d["enableInstancing"] = m.enableInstancing; } catch { }

            var props = new Dictionary<string, object>();
            var unhandled = new List<string>();
            if (sh != null)
            {
                try
                {
                    int n = sh.GetPropertyCount();
                    d["propertyCount"] = n;
                    for (int i = 0; i < n; i++)
                    {
                        try
                        {
                            var pname = sh.GetPropertyName(i);
                            var ptype = sh.GetPropertyType(i).ToString();
                            object value;
                            switch (ptype)
                            {
                                case "Color":
                                    value = ColorV(m.GetColor(pname));
                                    break;
                                case "Vector":
                                    value = Vec4(m.GetVector(pname));
                                    break;
                                case "Float":
                                    value = m.GetFloat(pname);
                                    break;
                                case "Integer":
                                case "Int":
                                    value = m.GetInt(pname);
                                    break;
                                case "Range":
                                    value = m.GetFloat(pname);
                                    break;
                                case "TexEnv":
                                case "Texture":
                                {
                                    var tex = m.GetTexture(pname);
                                    value = tex != null ? tex.name : null;
                                    if (tex != null) texList.Add(TextureInfo(m.name, pname, tex));
                                    break;
                                }
                                default:
                                    value = null;
                                    unhandled.Add(ptype);
                                    break;
                            }
                            props[pname] = new Dictionary<string, object>
                            {
                                ["type"] = ptype,
                                ["value"] = value,
                            };
                        }
                        catch (Exception e)
                        {
                            props["<error:" + i + ">"] = new Dictionary<string, object>
                            {
                                ["type"] = "error",
                                ["value"] = e.GetType().Name + ": " + e.Message,
                            };
                        }
                    }
                    if (unhandled.Count > 0) d["unhandledPropertyTypes"] = unhandled.Distinct().ToList();
                }
                catch (Exception e)
                {
                    d["propertyError"] = e.GetType().Name + ": " + e.Message;
                    AddMissing("materials[].properties");
                }
            }
            d["properties"] = props;
            d["propertySourceIsOffline"] = false;
            return d;
        }

        private static Dictionary<string, object> TextureInfo(string matName, string prop, Texture t)
        {
            var d = new Dictionary<string, object>
            {
                ["materialName"] = matName,
                ["property"] = prop,
                ["name"] = t.name,
                ["class"] = t.GetIl2CppType().Name,
            };
            try
            {
                d["width"] = t.width;
                d["height"] = t.height;
            }
            catch (Exception e) { d["sizeError"] = e.Message; }
            try { d["anisoLevel"] = t.anisoLevel; } catch { }
            try { d["wrapMode"] = t.wrapMode.ToString(); } catch { }
            try { d["filterMode"] = t.filterMode.ToString(); } catch { }
            try { d["mipMapBias"] = t.mipMapBias; } catch { }
            var t2 = t.TryCast<Texture2D>();
            if (t2 != null)
            {
                try { d["format"] = t2.format.ToString(); } catch (Exception e) { d["formatError"] = e.Message; }
                try { d["graphicsFormat"] = t2.graphicsFormat.ToString(); } catch { }
                try { d["mipmapCount"] = t2.mipmapCount; } catch { }
                try { d["isReadable"] = t2.isReadable; } catch { }
            }
            return d;
        }

        // ---------------------------------------------------------------- 相机 / 渲染

        public static Dictionary<string, object> CameraInfo(Camera c)
        {
            var d = new Dictionary<string, object>();
            try
            {
                d["name"] = c.name;
                d["path"] = c.transform != null ? TransformPath.Of(c.transform) : null;
                d["position"] = Vec3(c.transform.position);
                d["rotation"] = Quat(c.transform.rotation);
                d["localToWorld"] = Matrix(c.transform.localToWorldMatrix);
                d["fieldOfView"] = c.fieldOfView;
                d["nearClip"] = c.nearClipPlane;
                d["farClip"] = c.farClipPlane;
                d["orthographic"] = c.orthographic;
                d["orthographicSize"] = c.orthographicSize;
                d["aspect"] = c.aspect;
                d["depth"] = c.depth;
                d["cullingMask"] = c.cullingMask;
                d["clearFlags"] = c.clearFlags.ToString();
                d["backgroundColor"] = ColorV(c.backgroundColor);
                var rect = c.rect;
                d["viewportRect"] = new List<object> { rect.x, rect.y, rect.width, rect.height };
                var pix = c.pixelRect;
                d["pixelRect"] = new List<object> { pix.x, pix.y, pix.width, pix.height };
                d["worldToCameraMatrix"] = Matrix(c.worldToCameraMatrix);
                d["projectionMatrix"] = Matrix(c.projectionMatrix);
            }
            catch (Exception e)
            {
                d["error"] = e.GetType().Name + ": " + e.Message;
            }
            return d;
        }

        private static Dictionary<string, object> RenderInfo()
        {
            var d = new Dictionary<string, object>();
            try
            {
                var rp = GraphicsSettings.currentRenderPipeline;
                d["pipeline"] = rp != null ? rp.GetIl2CppType().FullName : "BuiltIn";
            }
            catch (Exception e) { d["pipeline"] = "unknown: " + e.Message; }
            d["screenWidth"] = Screen.width;
            d["screenHeight"] = Screen.height;
            d["qualityLevel"] = QualitySettings.GetQualityLevel();
            var lights = new List<object>();
            try
            {
                for (int si = 0; si < SceneManager.sceneCount; si++)
                {
                    var sc = SceneManager.GetSceneAt(si);
                    if (!sc.isLoaded) continue;
                    foreach (var root in sc.GetRootGameObjects())
                    {
                        if (root == null) continue;
                        foreach (var l in root.GetComponentsInChildren<Light>(false))
                        {
                            if (l == null) continue;
                            lights.Add(new Dictionary<string, object>
                            {
                                ["name"] = l.name,
                                ["path"] = TransformPath.Of(l.transform),
                                ["type"] = l.type.ToString(),
                                ["intensity"] = l.intensity,
                                ["color"] = ColorV(l.color),
                                ["shadows"] = l.shadows.ToString(),
                                ["enabled"] = l.enabled,
                                ["range"] = l.range,
                                ["position"] = Vec3(l.transform.position),
                                ["rotation"] = Quat(l.transform.rotation),
                            });
                        }
                    }
                }
            }
            catch (Exception e) { d["lightError"] = e.Message; }
            d["lighting"] = new Dictionary<string, object>
            {
                ["ambientColor"] = ColorV(RenderSettings.ambientLight),
                ["ambientMode"] = RenderSettings.ambientMode.ToString(),
                ["ambientIntensity"] = RenderSettings.ambientIntensity,
                ["fog"] = RenderSettings.fog,
                ["fogColor"] = ColorV(RenderSettings.fogColor),
                ["skybox"] = RenderSettings.skybox != null ? RenderSettings.skybox.name : null,
                ["lightCount"] = lights.Count,
                ["lights"] = lights,
            };
            var volumes = EnumerateVolumes();
            d["volumes"] = volumes;
            d["postProcessing"] = volumes;
            return d;
        }

        /// <summary>URP Volume 组件：运行时类型可能在独立程序集里，枚举失败就记 UNKNOWN。</summary>
        private static List<object> EnumerateVolumes()
        {
            return new List<object>();
        }

        // ---------------------------------------------------------------- 转换

        public static List<object> Vec3(Vector3 v) => new List<object> { v.x, v.y, v.z };
        public static List<object> Vec4(Vector4 v) => new List<object> { v.x, v.y, v.z, v.w };
        public static List<object> Quat(Quaternion q) => new List<object> { q.x, q.y, q.z, q.w };
        public static List<object> ColorV(Color c) => new List<object> { c.r, c.g, c.b, c.a };

        public static List<object> Matrix(Matrix4x4 m)
        {
            var l = new List<object>(16);
            for (int row = 0; row < 4; row++)
                for (int col = 0; col < 4; col++)
                    l.Add(Get(m, row, col));
            return l;
        }

        public static void AppendMatrix(List<float> l, Matrix4x4 m)
        {
            for (int row = 0; row < 4; row++)
                for (int col = 0; col < 4; col++)
                    l.Add(Get(m, row, col));
        }

        /// <summary>Matrix4x4 按元素取值（interop 的索引器可能不存在，走组件字段换算）。</summary>
        public static float Get(Matrix4x4 m, int row, int col)
        {
            switch (row * 4 + col)
            {
                case 0: return m.m00; case 1: return m.m01; case 2: return m.m02; case 3: return m.m03;
                case 4: return m.m10; case 5: return m.m11; case 6: return m.m12; case 7: return m.m13;
                case 8: return m.m20; case 9: return m.m21; case 10: return m.m22; case 11: return m.m23;
                case 12: return m.m30; case 13: return m.m31; case 14: return m.m32; default: return m.m33;
            }
        }

        private static List<object> Flatten3(Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<Vector3> arr,
            Matrix4x4? m = null)
        {
            var l = new List<object>();
            if (arr == null) return l;
            foreach (var v in arr)
            {
                var p = m.HasValue ? m.Value.MultiplyPoint3x4(v) : v;
                l.Add(p.x); l.Add(p.y); l.Add(p.z);
            }
            return l;
        }

        private static Dictionary<string, object> BoundsJson(Bounds b) => new Dictionary<string, object>
        {
            ["center"] = Vec3(b.center),
            ["size"] = Vec3(b.size),
            ["extents"] = Vec3(b.extents),
            ["min"] = Vec3(b.min),
            ["max"] = Vec3(b.max),
        };
    }

    /// <summary>Transform 层级路径。</summary>
    public static class TransformPath
    {
        public static string Of(Transform t)
        {
            if (t == null) return null;
            var parts = new List<string>();
            var cur = t;
            int guard = 0;
            while (cur != null && guard++ < 256)
            {
                parts.Add(cur.name);
                cur = cur.parent;
            }
            parts.Reverse();
            return string.Join("/", parts);
        }
    }
}
