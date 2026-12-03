import base64
import json
from typing import List, Literal, Optional, Tuple, TypeGuard

from instagrapi.exceptions import ClientNotFoundError, LocationNotFound, WrongCursorError
from instagrapi.extractors import extract_guide_v1, extract_location, extract_media_v1
from instagrapi.types import Guide, Location, Media
from instagrapi.utils.serialization import json_value

tab_keys_v1 = ("ranked", "recent")
LocationTab = Literal["ranked", "recent"]


def _valid_coordinate(value: object, limit: int) -> TypeGuard[float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and -limit <= value <= limit


class LocationMixin:
    """
    Helper class to get location
    """

    def location_search(self, lat: float, lng: float) -> List[Location]:
        """
        Get locations using lat and long

        Parameters
        ----------
        lat: float
            Latitude you want to search for
        lng: float
            Longitude you want to search for

        Returns
        -------
        List[Location]
            List of objects of Location
        """
        params = {
            "latitude": lat,
            "longitude": lng,
            # rankToken=c544eea5-726b-4091-a916-a71a35a76474 - self.uuid?
            # fb_access_token=EAABwzLixnjYBABK2YBFkT...pKrjju4cijEGYtcbIyCSJ0j4ZD
        }
        result = self.private_request("location_search/", params=params)
        locations = []
        for venue in result["venues"]:
            if "lat" not in venue:
                venue["lat"] = lat
                venue["lng"] = lng
            locations.append(extract_location(venue))
        return locations

    def location_search_name(self, name: str) -> List[Location]:
        """
        Get locations using a location name.

        Parameters
        ----------
        name: str
            Name you want to search for

        Returns
        -------
        List[Location]
            List of objects of Location
        """
        result = self.top_search(name)
        locations = []
        for place in result.get("places", []):
            location = extract_location(place)
            if location:
                locations.append(location)
        return locations

    def location_search_pk(self, location_pk: int) -> Location:
        """
        Resolve a location using its exact pk.

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location

        Returns
        -------
        Location
            An object of Location
        """
        location_pk = str(location_pk)
        info = self.location_info(location_pk)
        if (
            str(info.pk) == location_pk
            and info.external_id is not None
            and info.external_id > 0
            and info.external_id_source
        ):
            return info
        try:
            locations = self.location_search_name(info.name)
        except ClientNotFoundError as error:
            if (
                error.code != 404
                or str(info.pk) != location_pk
                or not info.name
                or info.external_id is not None
                or info.external_id_source is not None
                or not self.inject_sessionid_to_public()
            ):
                raise
            recovered = self._location_from_web_place(info)
            if recovered is None:
                raise
            return recovered
        for location in locations:
            if str(location.pk) == location_pk:
                return location
        return info

    def _location_from_web_place(self, info: Location) -> Optional[Location]:
        """Resolve a place against its permalink and the web editor's place search."""
        page = self.public_doc_id_graphql_request(
            "28572807415659320",
            {"location_id_str": str(info.pk), "show_nearby": False},
            referer=f"https://www.instagram.com/explore/locations/{info.pk}/",
            url=self.GRAPHQL_PUBLIC_WEB_API_URL,
            include_lsd=True,
            include_fb_dtsg=True,
            headers={"X-FB-Friendly-Name": "PolarisExploreLocationsContainerQuery"},
        )
        place = json_value(page, "xdt_location_get_web_info", "native_location_data", "location_info")
        if (
            not isinstance(place, dict)
            or str(place.get("location_id")) != str(info.pk)
            or place.get("name") != info.name
        ):
            return None
        lat, lng = place.get("lat"), place.get("lng")
        if not (_valid_coordinate(lat, 90) and _valid_coordinate(lng, 180)):
            return None

        search = self.public_doc_id_graphql_request(
            "39936483222632937",
            {"request": {"latitude": lat, "longitude": lng, "search_query": info.name}},
            referer="https://www.instagram.com/",
            url=self.GRAPHQL_PUBLIC_WEB_API_URL,
            include_lsd=True,
            include_fb_dtsg=True,
            headers={"X-FB-Friendly-Name": "PolarisAPILocationSearchQuery"},
        )
        rows = json_value(search, "ig_place_search", "meta_places")
        if not isinstance(rows, list):
            return None
        matches = [row for row in rows if isinstance(row, dict) and str(row.get("id")) == str(info.pk)]
        if len(matches) != 1:
            return None
        row = matches[0]
        if row.get("name") != info.name:
            return None
        row_lat, row_lng = row.get("latitude"), row.get("longitude")
        if not (_valid_coordinate(row_lat, 90) and _valid_coordinate(row_lng, 180)):
            return None
        if abs(row_lat - lat) >= 0.001 or abs(row_lng - lng) >= 0.001:
            return None
        # The editor uses the linked Facebook page when present. Its ID can differ from the place PK.
        page_id = row.get("best_page_fbid")
        if page_id is not None and type(page_id) not in (str, int):
            return None
        external_id, source = info.pk, "meta_places"
        if page_id not in (None, "", 0, "0"):
            digits = str(page_id)
            if not (digits.isascii() and digits.isdecimal()):
                return None
            try:
                external_id = int(digits)
            except ValueError:
                return None
            if external_id <= 0:
                return None
            source = "facebook_places"
        return info.model_copy(
            update={"lat": row_lat, "lng": row_lng, "external_id": external_id, "external_id_source": source}
        )

    def location_complete(self, location: Location) -> Location:
        """
        Smart complete of location

        Parameters
        ----------
        location: Location
            An object of location

        Returns
        -------
        Location
            An object of Location
        """
        assert location and isinstance(location, Location), f'Location is wrong "{location}" ({type(location)})'
        if location.pk and not location.lat:
            # search lat and lng
            info = self.location_info(location.pk)
            location.lat = info.lat
            location.lng = info.lng
        if location.pk and not location.external_id:
            resolved = self.location_search_pk(location.pk)
            location.external_id = resolved.external_id
            location.external_id_source = resolved.external_id_source
        elif not location.external_id and location.lat:
            # search extrernal_id and external_id_source
            try:
                venue = self.location_search(location.lat, location.lng)[0]
                location.external_id = venue.external_id
                location.external_id_source = venue.external_id_source
            except IndexError:
                pass
        if not location.pk and location.external_id:
            info = self.location_info(location.external_id)
            if info.name == location.name or (info.lat == location.lat and info.lng == location.lng):
                location.pk = location.external_id
        return location

    def location_build(self, location: Location) -> str:
        """
        Build correct location data

        Parameters
        ----------
        location: Location
            An object of location

        Returns
        -------
        str
        """
        if not location:
            return "{}"
        if location.pk and not location.external_id:
            location = self.location_search_pk(location.pk)
        elif not location.external_id and location.lat:
            try:
                location = self.location_search(location.lat, location.lng)[0]
            except IndexError:
                pass
        data = {
            "name": location.name,
            "address": location.address,
            "lat": location.lat,
            "lng": location.lng,
            "external_source": location.external_id_source,
            "facebook_places_id": location.external_id,
        }
        return json.dumps(data, separators=(",", ":"))

    def location_story_sticker_id(self, location: Location) -> str:
        """
        Build location id for story sticker tap models.

        Parameters
        ----------
        location: Location
            An object of location

        Returns
        -------
        str
        """
        if not location:
            return ""
        return str(location.external_id or location.pk or "")

    def location_info_v1(self, location_pk: int) -> Location:
        """
        Get a location using location pk

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location

        Returns
        -------
        Location
            An object of Location
        """
        result = self.private_request(f"locations/{location_pk}/location_info/")
        if not result.get("name"):
            # Sorry, this page isn't available.
            raise LocationNotFound(location_pk=location_pk, **result)
        # Only the explicit Facebook field identifies its provider. Generic
        # external IDs and explicitly supplied source fields keep their meaning.
        facebook_id = result.get("facebook_places_id")
        infer_facebook_source = (
            not result.get("external_id")
            and type(facebook_id) in (str, int)
            and "external_id_source" not in result
            and "external_source" not in result
        )
        location = extract_location(result)
        if infer_facebook_source and location.external_id is not None and location.external_id > 0:
            location.external_id_source = "facebook_places"
        return location

    def location_info(self, location_pk: int) -> Location:
        """
        Get a location using location pk

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location

        Returns
        -------
        Location
            An object of Location
        """
        return self.location_info_v1(location_pk)

    def location_medias_v1_chunk(
        self,
        location_pk: int,
        max_amount: int = 63,
        tab_key: LocationTab = "ranked",
        max_id: str = None,
    ) -> Tuple[List[Media], str]:
        """
        Get chunk of medias for a location and max_id (cursor) by Private Mobile API

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location
        max_amount: int, optional
            Maximum number of media to return, default is 27
        tab_key: str, optional
            Tab key: "ranked" or "recent", default is "ranked"
        max_id: str
            Max ID, default value is None

        Returns
        -------
        Tuple[List[Media], str]
            List of objects of Media and max_id
        """
        assert tab_key in tab_keys_v1, f'You must specify one of the options for "tab_key" {tab_keys_v1}'
        data = {
            "_uuid": self.uuid,
            "session_id": self.client_session_id,
            "tab": tab_key,
        }
        if max_id:
            try:
                [m_id, page_id, nm_ids] = json.loads(base64.b64decode(max_id))
            except Exception:
                raise WrongCursorError()
            data["max_id"] = m_id
            data["page"] = page_id
            data["next_media_ids"] = nm_ids
        medias = []
        result = self.private_request(
            f"locations/{location_pk}/sections/",
            data=data,
        )
        next_max_id = None
        if result.get("next_page") and result.get("next_max_id"):
            np = result.get("next_page")
            ids = result.get("next_media_ids")
            next_m_id = result.get("next_max_id")
            next_max_id = base64.b64encode(json.dumps([next_m_id, np, ids]).encode()).decode()
        for section in result.get("sections") or []:
            layout_content = section.get("layout_content") or {}
            nodes = layout_content.get("medias") or []
            for node in nodes:
                media = extract_media_v1(node["media"])
                medias.append(media)
        return medias, next_max_id

    def location_medias_v1(self, location_pk: int, amount: int = 63, tab_key: LocationTab = "ranked") -> List[Media]:
        """
        Get medias for a location by Private Mobile API

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location
        amount: int, optional
            Maximum number of media to return, default is 63
        tab_key: str, optional
            Tab key: "ranked" or "recent", default is "ranked"

        Returns
        -------
        List[Media]
            List of objects of Media
        """
        assert tab_key in tab_keys_v1, f'You must specify one of the options for "tab_key" {tab_keys_v1}'
        medias = []
        max_id = None
        while True:
            items, max_id = self.location_medias_v1_chunk(location_pk, amount, tab_key, max_id)
            medias.extend(items)
            if amount and len(medias) >= amount:
                break
            if not max_id:
                break
        if amount:
            medias = medias[:amount]
        return medias

    def location_medias_top_v1(self, location_pk: int, amount: int = 21) -> List[Media]:
        """
        Get top medias for a location

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location
        amount: int, optional
            Maximum number of media to return, default is 21

        Returns
        -------
        List[Media]
            List of objects of Media
        """
        return self.location_medias_v1(location_pk, amount, tab_key="ranked")

    def location_medias_top(self, location_pk: int, amount: int = 27) -> List[Media]:
        """
        Get top medias for a location

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location
        amount: int, optional
            Maximum number of media to return, default is 27

        Returns
        -------
        List[Media]
            List of objects of Media
        """
        return self.location_medias_top_v1(location_pk, amount)

    def location_medias_recent_v1(self, location_pk: int, amount: int = 63) -> List[Media]:
        """
        Get recent medias for a location

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location
        amount: int, optional
            Maximum number of media to return, default is 63

        Returns
        -------
        List[Media]
            List of objects of Media
        """
        return self.location_medias_v1(location_pk, amount, tab_key="recent")

    def location_medias_recent(self, location_pk: int, amount: int = 63) -> List[Media]:
        """
        Get recent medias for a location

        Parameters
        ----------
        location_pk: int
            Unique identifier for a location
        amount: int, optional
            Maximum number of media to return, default is 63

        Returns
        -------
        List[Media]
            List of objects of Media
        """
        return self.location_medias_recent_v1(location_pk, amount)

    def location_guides_v1(self, location_pk: int) -> List[Guide]:
        """
        Get guides by location_pk

        Parameters
        ----------
        location_pk: int

        Returns
        -------
        List[Guide]
            List of objects of Guide
        """
        location_pk = int(location_pk)
        result = self.private_request(f"guides/location/{location_pk}/")
        return [extract_guide_v1(item) for item in (result.get("guides") or [])]
