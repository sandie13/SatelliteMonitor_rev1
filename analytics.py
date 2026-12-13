"""Общая аналитика снимка и история выбранного спутника."""
from datetime import datetime, timezone, timedelta
import pandas as pd
import streamlit as st
import plotly.express as px


def distribution(values, edges, labels):
    # Интервалы включают левую границу, но не правую.
    return pd.cut(values, edges, labels=labels, right=False).value_counts(sort=False)


def render_analytics(snapshot, collection, cache_status):
    section = st.radio('Раздел аналитики', ['Общая', 'Историческая'], horizontal=True)
    if section == 'Общая':
        if not snapshot:
            st.info('Ожидание снимка координат.')
            return
        if cache_status:
            st.warning(cache_status)
        df = pd.DataFrame(snapshot)
        h, v = df['altitude_km'], df['speed_km_s']
        a,b,c = st.columns(3)
        a.metric('Спутников в снимке', len(df))
        b.metric('Средняя высота, км', f'{h.mean():.2f}')
        c.metric('Средняя скорость, км/с', f'{v.mean():.3f}')
        st.caption('UTC снимка: ' + str(df['timestamp'].iloc[0]))
        for values, edges, labels, title in [
            (h, [0,500,1000,2000,35000,float('inf')], ['0–500','500–1000','1000–2000','2000–35000','≥35000'], 'Высота, км'),
            (v, [0,3,5,7,8,float('inf')], ['0–3','3–5','5–7','7–8','≥8'], 'Скорость, км/с')]:
            counts = distribution(values, edges, labels)
            chart = pd.DataFrame({title: labels, 'Спутников': counts.to_numpy()})
            st.plotly_chart(px.bar(chart, x=title, y='Спутников', title='Распределение: '+title), use_container_width=True)
        st.dataframe(pd.DataFrame({'Параметр':['Высота, км','Скорость, км/с'], 'Минимум':[h.min(),v.min()], 'Среднее':[h.mean(),v.mean()], 'Максимум':[h.max(),v.max()]}), hide_index=True)
        st.caption('Группы по текущей высоте, не классификация орбит.')
        return
    if collection is None:
        st.warning('MongoDB недоступна.')
        return
    st.caption('История хранится для ограниченной выборки спутников. Время — UTC.')
    with st.form('history_analytics'):
        sid = st.number_input('NORAD ID', min_value=1, value=25544, step=1)
        hours = st.selectbox('Период, часов', [1,6,24,168])
        submitted = st.form_submit_button('Построить графики')
    if submitted:
        st.session_state.pop('analytics_history', None)
        end = datetime.now(timezone.utc)
        query = {'satellite_id':int(sid), 'timestamp':{'$gte':end-timedelta(hours=hours),'$lte':end}}
        try:
            with st.spinner('Запрос истории MongoDB...'):
                # Статистика по всем измерениям выбранного спутника за период.
                stats = list(collection.aggregate([{'$match':query},{'$group':{'_id':None,'count':{'$sum':1},'name':{'$first':'$name'}, **{f'{field}_{op}':{'$'+op:'$'+field} for field in ('altitude_km','speed_km_s') for op in ('min','avg','max')}}}], maxTimeMS=15000))
                # Графики ограничены 5000 последними измерениями.
                rows = list(collection.find(query, {'_id':0,'timestamp':1,'altitude_km':1,'speed_km_s':1}).sort('timestamp',-1).limit(5000).max_time_ms(15000))
            st.session_state['analytics_history'] = (int(sid),hours,stats,rows)
        except Exception as exc:
            st.error('Ошибка запроса: '+type(exc).__name__)
    result = st.session_state.get('analytics_history')
    if not result or result[:2] != (int(sid),hours):
        return
    _,_,stats,rows = result
    if not stats or not rows:
        st.info('За выбранный период измерений нет.')
        return
    s = stats[0]
    st.subheader(str(s['name']))
    st.metric('Измерений за период', s['count'])
    st.dataframe(pd.DataFrame([{'Параметр':label, 'Минимум':s[field+'_min'], 'Среднее':s[field+'_avg'], 'Максимум':s[field+'_max']} for field,label in [('altitude_km','Высота, км'),('speed_km_s','Скорость, км/с')]]), hide_index=True)
    df = pd.DataFrame(rows).sort_values('timestamp')
    st.caption(f'На графиках {len(df)} последних измерений из {s["count"]}.')
    for field,label in [('altitude_km','Высота, км'),('speed_km_s','Скорость, км/с')]:
        st.plotly_chart(px.line(df,x='timestamp',y=field,labels={'timestamp':'UTC',field:label},title=label),use_container_width=True)
