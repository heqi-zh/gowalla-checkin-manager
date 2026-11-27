/* Offline map layers and linked features, in geographic coordinates. */
const Atlas = (() => {
  let baseData, detailMap, points;
  function loadBase() {
    if (!baseData) baseData = Promise.all(['countries','cities'].map(async name => {
      const response = await fetch('/vendor/' + name + '.json');
      if (!response.ok) throw Error('底图读取失败');
      return response.json();
    })).catch(error => { baseData = null; throw error; });
    return baseData;
  }

  function create(id) {
    const map = L.map(id, {crs:L.CRS.EPSG4326, zoomSnap:0.1, minZoom:0, maxZoom:17,
      fadeAnimation:false,scrollWheelZoom:false, maxBounds:[[-91,-210],[91,210]], attributionControl:true});
    map.attributionControl.setPrefix(false);
    map.attributionControl.addAttribution('Natural Earth · 离线地理底图');
    L.control.scale({imperial:false,position:'bottomleft'}).addTo(map);
    map.createPane('geography').style.zIndex = 230;
    map.createPane('cities').style.zIndex = 260;
    loadBase().then(([world,cities]) => {
      L.geoJSON(world,{pane:'geography',interactive:false,style:{
        color:'#b9c5d0',weight:0.8,fill:true,fillColor:'#f7f8f9',fillOpacity:1
      }}).addTo(map);
      const labels = L.layerGroup().addTo(map);
      function refresh() {
        labels.clearLayers();
        const zoom = map.getZoom(), bounds = map.getBounds();
        const occupied = [];
        for (const [name,lon,lat,rank] of cities) {
          if (rank > zoom + 0.5 || !bounds.contains([lat,lon])) continue;
          const p = map.latLngToContainerPoint([lat,lon]);
          if (occupied.some(q => Math.abs(p.x-q.x)<90 && Math.abs(p.y-q.y)<32)) continue;
          occupied.push(p);
          const label = document.createElement('span');
          label.textContent = name;
          L.marker([lat,lon],{pane:'cities',interactive:false,keyboard:false,
            icon:L.divIcon({className:'city-label',html:label,iconSize:null})}).addTo(labels);
        }
      }
      map.on('moveend',refresh);
      refresh();
    }).catch(() => map.attributionControl.addAttribution('底图加载失败'));
    if (id === 'point-map') {
      const graticule = L.layerGroup().addTo(map);
      function coordinates() {
        graticule.clearLayers();
        const z = map.getZoom();
        if (z < 6) return;
        const box = map.getBounds(), span = box.getEast()-box.getWest();
        const step = Math.pow(10,Math.floor(Math.log10(span/4)));
        const spacing = span/step > 12 ? 5*step : step;
        const style = {pane:'geography',weight:0.75,color:'#a5b2c2',dashArray:'3 5',interactive:false};
        for (let x = Math.ceil(box.getWest()/spacing)*spacing; x <= box.getEast(); x += spacing) {
          L.polyline([[box.getSouth(),x],[box.getNorth(),x]],style).addTo(graticule);
        }
        for (let y = Math.ceil(box.getSouth()/spacing)*spacing; y <= box.getNorth(); y += spacing) {
          L.polyline([[y,box.getWest()],[y,box.getEast()]],style).addTo(graticule);
        }
        graticule.eachLayer(line=>line.bringToFront());
      }
      map.on('moveend',coordinates);
    }
    return map;
  }

  // Deposit raw counts on a geographic raster. Smooth before log scaling so
  // neighboring counts add linearly and a query can still report exact counts.
  function heatImage(bins) {
    const scale = 3, width = 360*scale, height = 180*scale;
    const field = new Float64Array(width*height);
    const sigma = 1.15*scale, radius = Math.ceil(3*sigma);
    const kernel = [];
    for (let dy=-radius; dy<=radius; dy++) {
      for (let dx=-radius; dx<=radius; dx++) {
        const weight = Math.exp(-(dx*dx+dy*dy)/(2*sigma*sigma));
        if (weight >= 0.01) kernel.push([dx,dy,weight]);
      }
    }
    for (const [y,x,count] of bins) {
      const cx = scale*x+1, cy = scale*(179-y)+1;
      for (const [dx,dy,weight] of kernel) {
        const row = cy+dy;
        if (row>=0 && row<height) field[row*width+(cx+dx+width)%width] += count*weight;
      }
    }
    const max = field.reduce((a,b)=>Math.max(a,b),0);
    const palette = [[92,86,178],[125,85,190],[199,76,152],[238,92,99],[252,156,71],[255,222,100]];
    const canvas = document.createElement('canvas');
    canvas.width=width; canvas.height=height;
    const ctx=canvas.getContext('2d'), pixel=ctx.createImageData(width,height);
    for (let i=0; i<field.length; i++) {
      if (field[i]===0) continue;
      const t = Math.log1p(field[i])/Math.log1p(max);
      const position=t*(palette.length-1), k=Math.min(Math.floor(position),palette.length-2);
      for(let c=0;c<3;c++) pixel.data[i*4+c]=palette[k][c]+(position-k)*(palette[k+1][c]-palette[k][c]);
      pixel.data[i*4+3]=Math.round(246*Math.min(1, t*1.8));
    }
    ctx.putImageData(pixel,0,0);
    return canvas.toDataURL('image/png');
  }

  async function world(batch) {
    const map = create('world-map');
    map.fitBounds([[-57,-170],[78,172]],{animate:false});
    const note = document.getElementById('world-info');
    const response = await fetch('/api/grid');
    if (!response.ok) throw Error('全球分布暂时不可用');
    const grid = await response.json();
    if(grid.batch !== batch) throw Error('批次已更新，请刷新页面');
    map.createPane('heat').style.zIndex = 250;
    map.setMaxZoom(6);
    const heat = L.imageOverlay(heatImage(grid.bins),[[-90,-180],[90,180]],{pane:'heat',interactive:false});
    await new Promise((resolve,reject)=>heat.once('load',resolve).once('error',()=>reject(Error('热力图加载失败'))).addTo(map));
    const counts=new Map(grid.bins.map(([y,x,count])=>[y*360+x,count]));
    let selected;
    map.on('click',({latlng})=>{
      const {lat,lng}=latlng;
      if(lat < -90 || lat > 90 || lng < -180 || lng > 180) return;
      const y=Math.min(179,Math.floor(lat+90)), x=Math.min(359,Math.floor(lng+180));
      const count=counts.get(y*360+x)||0;
      if(selected) selected.remove();
      selected=L.rectangle([[y-90,x-180],[y-89,x-179]],{weight:2,color:'#343149',fill:false,interactive:false}).addTo(map);
      note.textContent='所选 1° 网格 · 纬度 '+(y-90)+'° 至 '+(y-89)+'°，经度 '+(x-180)+'° 至 '+(x-179)+'° · '+count.toLocaleString()+' 条签到（读取副本 '+grid.node+'）';
    });
    note.textContent='数据来自全量副本 '+grid.node+' · 按签到次数平滑着色 · 点击地图，查看该 1° 网格的实际记录数。';
    document.getElementById('world-map').dataset.loaded = 'true';
  }

  function plot(data) {
    const panel = document.getElementById('point-panel');
    panel.hidden = !data.rows.length;
    if(panel.hidden) return;
    if (!detailMap) {
      detailMap = create('point-map');
      points = L.layerGroup().addTo(detailMap);
    }
    detailMap.invalidateSize();
    detailMap.closePopup();
    points.clearLayers();
    const groups = new Map();
    const tableRows = [...document.querySelectorAll('#results tbody tr')];
    data.rows.forEach((row,i)=>{
      const key = [row.latitude,row.longitude].join(',');
      if (!groups.has(key)) groups.set(key,[]);
      groups.get(key).push({row,i});
    });
    const positions = [];
    let focusCase;
    const info = document.getElementById('point-info');
    for(const members of groups.values()) {
      const {latitude,longitude} = members[0].row;
      const pos = [Number(latitude),Number(longitude)];
      positions.push(pos);
      const placesAtTime = new Map();
      for (const {row} of members) {
        if (!placesAtTime.has(row.checked_at)) placesAtTime.set(row.checked_at,new Set());
        placesAtTime.get(row.checked_at).add(row.location_id);
      }
      const ambiguous = [...placesAtTime.values()].some(places => places.size > 1);
      const label = ambiguous ? '同刻异址' : members.length > 1 ? '多次签到' : '签到';
      const marker = L.marker(pos,{title:label+' · '+members.length+' 条记录',
        zIndexOffset:ambiguous ? 10000 : 0,
        icon:L.divIcon({className:'checkin-pin'+(ambiguous?' ambiguous':members.length>1?' shared':''),
          html:'<span>'+members.length+'</span>',iconSize:[24,24],iconAnchor:[12,12]})}).addTo(points);
      function select() {
        tableRows.forEach(tr=>tr.classList.remove('selected-row'));
        const detail = document.createElement('div');
        const heading = document.createElement('strong');
        heading.textContent=label+' · 节点 '+data.node+' · '+members.length+' 条';
        detail.append(heading);
        for(const {row,i} of members) {
          tableRows[i].classList.add('selected-row');
          const item=document.createElement('p');
          item.textContent=row.checked_at+' · 地点 '+row.location_id+' · 原始行 '+row.line_no;
          detail.append(item);
        }
        const osm=document.createElement('a');
        osm.href='https://www.openstreetmap.org/?mlat='+pos[0]+'&mlon='+pos[1]+'#map=16/'+pos[0]+'/'+pos[1];
        osm.target='_blank'; osm.rel='noopener noreferrer'; osm.textContent='查看街道底图 ↗'; detail.append(osm);
        info.textContent='纬度 '+latitude+' · 经度 '+longitude+' · '+heading.textContent;
        L.popup({maxHeight:155,minWidth:195}).setLatLng(pos).setContent(detail).openOn(detailMap);
      }
      marker.on('click',select);
      if (ambiguous) focusCase = select;
      for(const {i,row} of members) {
        const button=document.createElement('button');
        button.type='button'; button.className='locate-row'; button.textContent=row.line_no;
        button.title='在地图中定位原始行 '+row.line_no;
        tableRows[i].lastElementChild.replaceChildren(button);
        button.onclick=()=>{detailMap.panTo(pos,{animate:false});select();panel.scrollIntoView({block:'center'});};
      }
    }
    const fit=()=>detailMap.fitBounds(L.latLngBounds(positions),{padding:[35,28],maxZoom:15,animate:false});
    document.getElementById('fit-map').onclick=fit;
    document.getElementById('point-meta').textContent='本页 '+data.rows.length+' 条签到 · '+groups.size+' 个坐标';
    info.textContent='点击点位查看原始行；数字为本页该坐标的签到次数。';
    fit();
    if (focusCase && new URLSearchParams(location.search).get("case")==="1") focusCase();
  }
  return {world,plot};
})();
