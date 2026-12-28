// Path-finding on the server's navmeshes, for Python's ctypes. Build with build.sh.
// Positions are the game's: x, y (height, negative is up), z.
#include <DetourCommon.h>
#include <DetourNavMesh.h>
#include <DetourNavMeshQuery.h>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace
{
struct SetHeader
{
    int             magic, version, numTiles;
    dtNavMeshParams params;
};
struct TileHeader
{
    dtTileRef ref;
    int       size;
};
struct Nav
{
    dtNavMesh*     mesh  = nullptr;
    dtNavMeshQuery query;
    dtQueryFilter  filter;
};

const float kNear[3] = { 3.0f, 6.0f, 3.0f };
const float kFar[3]  = { 30.0f, 60.0f, 30.0f };

dtPolyRef nearest(Nav* n, const float* game, float* out)
{
    const float p[3] = { game[0], -game[1], -game[2] };
    dtPolyRef   ref  = 0;
    n->query.findNearestPoly(p, kNear, &n->filter, &ref, out);
    if (!ref)
    {
        n->query.findNearestPoly(p, kFar, &n->filter, &ref, out);
    }
    return ref;
}

const unsigned char kLedge = 5; // our own kind of ground, for the links over ledges

// The mesh links ledges to the ground below in both directions, because monsters may climb them. Players can only drop
// down, so without `climb` each link becomes one-way. Some are just steep spots, so with `climb` they stay, but cost so
// much that a route takes as few as it can. Has to happen before the tile is added.
void prepareLedges(unsigned char* data, bool climb)
{
    const auto* h = reinterpret_cast<const dtMeshHeader*>(data);
    if (h->magic != DT_NAVMESH_MAGIC || h->version != DT_NAVMESH_VERSION)
    {
        return;
    }
    auto* polys = reinterpret_cast<dtPoly*>(data + dtAlign4(sizeof(dtMeshHeader)) + dtAlign4(sizeof(float) * 3 * h->vertCount));
    for (int i = 0; i < h->polyCount; ++i)
    {
        if (polys[i].getType() == DT_POLYTYPE_OFFMESH_CONNECTION)
        {
            polys[i].setArea(kLedge);
        }
    }
    auto* links = reinterpret_cast<dtOffMeshConnection*>(
        data + dtAlign4(sizeof(dtMeshHeader)) + dtAlign4(sizeof(float) * 3 * h->vertCount) + dtAlign4(sizeof(dtPoly) * h->polyCount) +
        dtAlign4(sizeof(dtLink) * h->maxLinkCount) + dtAlign4(sizeof(dtPolyDetail) * h->detailMeshCount) + dtAlign4(sizeof(float) * 3 * h->detailVertCount) +
        dtAlign4(sizeof(unsigned char) * 4 * h->detailTriCount) + dtAlign4(sizeof(dtBVNode) * h->bvNodeCount));
    for (int i = 0; i < h->offMeshConCount; ++i)
    {
        if (!climb && links[i].pos[1] > links[i].pos[4]) // starts at the top
        {
            links[i].flags &= ~DT_OFFMESH_CON_BIDIR;
        }
    }
}

float frand()
{
    return static_cast<float>(rand()) / (static_cast<float>(RAND_MAX) + 1.0f);
}

void toGame(const float* p, float* out)
{
    out[0] = p[0];
    out[1] = -p[1];
    out[2] = -p[2];
}
} // namespace

extern "C"
{
    void nav_free(void* h)
    {
        auto* n = static_cast<Nav*>(h);
        if (n)
        {
            dtFreeNavMesh(n->mesh);
            delete n;
        }
    }

    void* nav_load(const char* path, int climb)
    {
        FILE* f = fopen(path, "rb");
        if (!f)
        {
            return nullptr;
        }
        SetHeader h{};
        auto*     n = new Nav;
        n->mesh     = dtAllocNavMesh();
        bool ok     = fread(&h, sizeof h, 1, f) == 1 && h.magic == ('M' << 24 | 'S' << 16 | 'E' << 8 | 'T') && h.version == 1 &&
                  !dtStatusFailed(n->mesh->init(&h.params));
        for (int i = 0; ok && i < h.numTiles; ++i)
        {
            TileHeader t{};
            if (fread(&t, sizeof t, 1, f) != 1 || !t.ref || t.size <= 0)
            {
                break;
            }
            auto* data = static_cast<unsigned char*>(dtAlloc(t.size, DT_ALLOC_PERM));
            const bool read = data && fread(data, t.size, 1, f) == 1;
            if (read)
            {
                prepareLedges(data, climb != 0);
            }
            if (!read || dtStatusFailed(n->mesh->addTile(data, t.size, DT_TILE_FREE_DATA, t.ref, nullptr)))
            {
                dtFree(data);
                ok = false;
            }
        }
        fclose(f);
        // Same rule as the server: everything except disabled polygons (0x10)
        n->filter.setIncludeFlags(0xFFFF);
        n->filter.setExcludeFlags(0x10);
        n->filter.setAreaCost(kLedge, climb ? 100.0f : 1.0f);
        if (!ok || dtStatusFailed(n->query.init(n->mesh, 65535)))
        {
            nav_free(n);
            return nullptr;
        }
        return n;
    }

    // Corners of the route, at most `max`. Returns how many; 0 when there is no route all the way.
    int nav_path(void* h, const float* from, const float* to, float* out, int max)
    {
        auto*            n = static_cast<Nav*>(h);
        float            a[3], b[3];
        const auto       ra = nearest(n, from, a), rb = nearest(n, to, b);
        static dtPolyRef polys[4096];
        static float     straight[4096 * 3];
        int              count = 0, corners = 0;
        if (!ra || !rb || dtStatusFailed(n->query.findPath(ra, rb, a, b, &n->filter, polys, &count, 4096)) || !count || polys[count - 1] != rb)
        {
            return 0;
        }
        n->query.findStraightPath(a, b, polys, count, straight, nullptr, nullptr, &corners, max < 4096 ? max : 4096);
        for (int i = 0; i < corners; ++i)
        {
            toGame(straight + i * 3, out + i * 3);
        }
        return corners;
    }

    // A random reachable spot within about `radius` of a point.
    int nav_random(void* h, const float* around, float radius, float* out)
    {
        auto*      n = static_cast<Nav*>(h);
        float      a[3], b[3];
        dtPolyRef  found = 0;
        const auto ref   = nearest(n, around, a);
        if (!ref || dtStatusFailed(n->query.findRandomPointAroundCircle(ref, a, radius, &n->filter, frand, &found, b)))
        {
            return 0;
        }
        toGame(b, out);
        return 1;
    }

    // Is there ground exactly here, at most `reach` higher or lower? Gives its height.
    int nav_floor(void* h, const float* at, float reach, float* y)
    {
        auto*       n = static_cast<Nav*>(h);
        const float p[3] = { at[0], -at[1], -at[2] }, box[3] = { 0.1f, reach, 0.1f };
        float       a[3], height = 0;
        dtPolyRef   ref = 0;
        n->query.findNearestPoly(p, box, &n->filter, &ref, a);
        if (!ref || dtVdist2DSqr(p, a) > 0.01f || dtStatusFailed(n->query.getPolyHeight(ref, a, &height)) || std::fabs(height - p[1]) > reach)
        {
            return 0;
        }
        *y = -height;
        return 1;
    }

    // The ground height under or over a point. Returns 0 when it is off the mesh.
    int nav_height(void* h, const float* at, float* y)
    {
        auto*      n = static_cast<Nav*>(h);
        float      a[3], height = 0;
        const auto ref = nearest(n, at, a);
        if (!ref || dtStatusFailed(n->query.getPolyHeight(ref, a, &height)))
        {
            return 0;
        }
        *y = -height;
        return 1;
    }
}
